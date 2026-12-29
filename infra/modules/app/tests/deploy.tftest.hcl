# Offline checks of the module's dev and prod settings (ADR-0026): mock AWS, no account, no cost.
#   terraform -chdir=infra/modules/app init -backend=false && terraform -chdir=infra/modules/app test
# What they prove: with every new variable at its default, the image-build parts and the ECR
# lifecycle rule are exactly as dev was created; prod builds nothing and runs dev's image by digest.

mock_provider "aws" {
  mock_data "aws_iam_policy_document" { # the real one only renders JSON; any valid policy will do
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
  mock_resource "aws_iam_role" { # made-up values only need the right shape
    defaults = { arn = "arn:aws:iam::111122223333:role/mock" }
  }
  mock_resource "aws_sns_topic" {
    defaults = { arn = "arn:aws:sns:ap-south-1:111122223333:mock" }
  }
  mock_resource "aws_apigatewayv2_api" {
    defaults = { execution_arn = "arn:aws:execute-api:ap-south-1:111122223333:mock", api_endpoint = "https://mock.execute-api.ap-south-1.amazonaws.com" }
  }
  mock_resource "aws_lambda_function" {
    defaults = { arn = "arn:aws:lambda:ap-south-1:111122223333:function:mock", invoke_arn = "arn:aws:apigateway:ap-south-1:lambda:path/2015-03-31/functions/arn:aws:lambda:ap-south-1:111122223333:function:mock/invocations" }
  }
  mock_resource "aws_s3_bucket" {
    defaults = { arn = "arn:aws:s3:::mock", bucket_regional_domain_name = "mock.s3.ap-south-1.amazonaws.com" }
  }
  mock_resource "aws_dynamodb_table" {
    defaults = { arn = "arn:aws:dynamodb:ap-south-1:111122223333:table/mock" }
  }
  mock_resource "aws_cloudwatch_log_group" {
    defaults = { arn = "arn:aws:logs:ap-south-1:111122223333:log-group:mock" }
  }
  mock_resource "aws_ecr_repository" {
    defaults = { arn = "arn:aws:ecr:ap-south-1:111122223333:repository/mock", repository_url = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/mock" }
  }
  mock_resource "aws_cloudfront_distribution" {
    defaults = { arn = "arn:aws:cloudfront::111122223333:distribution/MOCK", domain_name = "mock.cloudfront.net" }
  }
  mock_resource "aws_cloudfront_function" {
    defaults = { arn = "arn:aws:cloudfront::111122223333:function/mock" }
  }
  mock_resource "aws_lambda_function_url" {
    defaults = { function_url = "https://mockurlid0123.lambda-url.ap-south-1.on.aws/" }
  }
  mock_resource "aws_cognito_user_pool" {
    defaults = { id = "ap-south-1_mock", endpoint = "cognito-idp.ap-south-1.amazonaws.com/ap-south-1_mock" }
  }
  override_data {
    target = data.aws_caller_identity.this
    values = { account_id = "111122223333" }
  }
  override_data {
    target = data.aws_region.this
    values = { name = "ap-south-1" }
  }
}

mock_provider "random" {}

variables {
  chat_lambda_zip    = "versions.tf" # any file: the module only hashes it
  pipeline_image_tag = "abc1234-0123456789"
}

run "defaults_keep_dev_as_it_was" {
  command = apply
  variables {
    name = "aref-dev"
  }
  assert {
    condition     = length(aws_ecr_repository.pipeline) == 1 && length(aws_codebuild_project.pipeline_image) == 1
    error_message = "dev must keep its own image repository and build project"
  }
  assert {
    condition = aws_ecr_lifecycle_policy.pipeline[0].policy == jsonencode({ rules = [{
      rulePriority = 1, description = "keep the last 5 images",
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 5 },
    action = { type = "expire" } }] })
    error_message = "the default lifecycle rule must be byte-for-byte the one dev was created with"
  }
  assert {
    condition     = aws_iam_role.chat.permissions_boundary == null && aws_iam_role.pipeline.permissions_boundary == null
    error_message = "no boundary unless one is asked for"
  }
  assert {
    condition     = length(aws_iam_role_policy.pipeline_pull_shared) == 0
    error_message = "dev pulls from its own repository; no extra pull right"
  }
  assert {
    condition     = endswith(aws_lambda_function.pipeline[0].image_uri, ":abc1234-0123456789")
    error_message = "dev runs its own repository's tag"
  }
  assert {
    condition     = aws_lambda_function.chat.environment[0].variables["RATE_LIMIT"] == "dynamodb://aref-dev-state"
    error_message = "the chat Lambda counts questions per minute in the state table, shared by every copy"
  }
  # ADR-0028: with no Google settings, sign-in is exactly as it was before
  assert {
    condition     = length(aws_cognito_identity_provider.google) == 0
    error_message = "no Google provider unless its client id and secret are given"
  }
  assert {
    condition = (tolist(aws_cognito_user_pool_client.web[0].supported_identity_providers) == tolist(["COGNITO"])
    && toset(aws_cognito_user_pool_client.web[0].allowed_oauth_scopes) == toset(["openid", "email"]))
    error_message = "Google off: the app client keeps COGNITO only and the scopes openid email"
  }
  assert {
    condition = (!contains(keys(aws_lambda_function.chat.environment[0].variables), "AUTH_USERINFO_URL")
    && jsondecode(aws_s3_object.site_config.content).auth == { domain = "https://${aws_cognito_user_pool_domain.web[0].domain}.auth.ap-south-1.amazoncognito.com", client_id = aws_cognito_user_pool_client.web[0].id, scope = "openid email" })
    error_message = "Google off: no userInfo setting, and config.json is as it was (no google key)"
  }
  assert {
    condition     = output.google_sign_in_url == "" && endswith(output.google_redirect_uri, ".auth.ap-south-1.amazoncognito.com/oauth2/idpresponse")
    error_message = "the redirect URI Google needs is known before Google is switched on"
  }
}

run "google_sign_in_on" {
  command = apply
  variables {
    name                 = "aref-dev"
    google_client_id     = "1234-test.apps.googleusercontent.com"
    google_client_secret = "test-secret"
  }
  assert {
    condition = (length(aws_cognito_identity_provider.google) == 1
      && aws_cognito_identity_provider.google[0].provider_type == "Google"
    && aws_cognito_identity_provider.google[0].provider_details["authorize_scopes"] == "openid email profile")
    error_message = "one Google provider, asking Google for openid email profile"
  }
  assert {
    condition     = aws_cognito_identity_provider.google[0].attribute_mapping == tomap({ email = "email", given_name = "given_name", name = "name", username = "sub" })
    error_message = "map e-mail, the names and the id; not email_verified (it would move a test user's alias)"
  }
  assert {
    condition = (tolist(aws_cognito_user_pool_client.web[0].supported_identity_providers) == tolist(["COGNITO", "Google"])
    && contains(aws_cognito_user_pool_client.web[0].allowed_oauth_scopes, "profile"))
    error_message = "the app client offers both the test accounts and Google, and the profile scope"
  }
  assert {
    condition     = aws_lambda_function.chat.environment[0].variables["AUTH_USERINFO_URL"] == "${output.sign_in_domain}/oauth2/userInfo"
    error_message = "the chat Lambda reads a Google user's first name from Cognito's userInfo"
  }
  assert {
    condition     = jsondecode(aws_s3_object.site_config.content).auth.google == true && jsondecode(aws_s3_object.site_config.content).auth.scope == "openid email profile"
    error_message = "the page shows the Google button"
  }
  assert {
    condition     = startswith(output.google_sign_in_url, "${output.sign_in_domain}/oauth2/authorize?identity_provider=Google&")
    error_message = "the Google sign-in address skips the Cognito form"
  }
}

run "google_id_without_its_secret_is_refused" {
  command = plan
  variables {
    name             = "aref-dev"
    google_client_id = "1234-test.apps.googleusercontent.com"
  }
  expect_failures = [var.google_client_secret]
}

run "dev_with_the_deploy_settings" {
  command = apply
  variables {
    name                 = "aref-dev"
    permissions_boundary = "aref-workload-boundary"
    ecr_keep_tag_prefix  = "release-"
    ecr_pull_extra_names = ["aref-prod"]
  }
  assert {
    condition     = aws_iam_role.chat.permissions_boundary == "arn:aws:iam::111122223333:policy/aref-workload-boundary"
    error_message = "every role wears the boundary"
  }
  assert {
    condition     = aws_iam_role.codebuild[0].permissions_boundary == aws_iam_role.chat.permissions_boundary
    error_message = "the build role wears it too"
  }
  assert {
    condition     = jsondecode(aws_ecr_lifecycle_policy.pipeline[0].policy).rules[0].selection.tagPrefixList == ["release-"]
    error_message = "released images are kept by the first rule"
  }
  assert {
    condition     = jsondecode(aws_ecr_lifecycle_policy.pipeline[0].policy).rules[1].selection.tagStatus == "any"
    error_message = "the last-5 rule comes second"
  }
}

run "prod_builds_nothing_and_runs_dev_image" {
  command = apply
  variables {
    name                   = "aref-prod"
    pipeline_build_enabled = false
    pipeline_image_tag     = ""
    pipeline_image_uri     = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-pipeline@sha256:0000000000000000000000000000000000000000000000000000000000000000"
    permissions_boundary   = "aref-workload-boundary"
  }
  assert {
    condition = (length(aws_ecr_repository.pipeline) == 0 && length(aws_codebuild_project.pipeline_image) == 0
    && length(aws_iam_role.codebuild) == 0 && length(aws_ecr_lifecycle_policy.pipeline) == 0)
    error_message = "prod has no image repository and no build project"
  }
  assert {
    condition     = aws_lambda_function.pipeline[0].image_uri == var.pipeline_image_uri
    error_message = "prod runs exactly the digest it was given"
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.pipeline_pull_shared[0].policy).Statement[0].Resource == "arn:aws:ecr:ap-south-1:111122223333:repository/aref-dev-pipeline"
    error_message = "prod's pipeline role may pull from dev's repository, and only that one"
  }
  assert {
    condition     = output.ecr_repository_url == "" && output.codebuild_project == ""
    error_message = "outputs are empty where nothing exists"
  }
}

run "a_tag_is_not_a_digest" {
  command = plan
  variables {
    name               = "aref-prod"
    pipeline_image_uri = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-pipeline:latest"
  }
  expect_failures = [var.pipeline_image_uri]
}

# ADR-0030: no graph id → no graph route (no variable, no grant). A graph id → the chat may read
# that one graph and start its compute, and nothing else: no Write/DeleteDataViaQuery.
run "graph_route_off_by_default" {
  command = plan
  variables {
    name = "aref-dev"
  }
  assert {
    condition     = !contains(keys(aws_lambda_function.chat.environment[0].variables), "NEPTUNE_GRAPH_ID")
    error_message = "without kg_graph_id the chat must not get a graph"
  }
  assert {
    condition     = length(data.aws_iam_policy_document.chat_graph.statement) == 0
    error_message = "without kg_graph_id the chat must get no graph grant"
  }
}

run "graph_route_reads_one_graph_only" {
  command = plan
  variables {
    name        = "aref-dev"
    kg_graph_id = "g-abc123"
  }
  assert {
    condition     = aws_lambda_function.chat.environment[0].variables["NEPTUNE_GRAPH_ID"] == "g-abc123"
    error_message = "the chat must be told the graph id"
  }
  assert {
    condition     = toset(flatten([for s in data.aws_iam_policy_document.chat_graph.statement : s.actions if s.sid == "ReadTheKnowledgeGraph"])) == toset(["neptune-graph:ReadDataViaQuery", "neptune-graph:StartGraph"])
    error_message = "the chat may only read the graph (and start its compute)"
  }
  assert {
    condition     = one([for s in data.aws_iam_policy_document.chat_graph.statement : s.resources if s.sid == "ReadTheKnowledgeGraph"]) == toset(["arn:aws:neptune-graph:ap-south-1:111122223333:graph/g-abc123"])
    error_message = "the grant must name exactly one graph"
  }
}

# ADR-0029: the agent service image. Dev gets its repository and build project at once; the API
# keeps calling the zip function until an image tag is given, then calls the service function.
# The zip function is never removed by the switch.
run "service_off_until_its_image_exists" {
  command = apply
  variables {
    name = "aref-dev"
  }
  assert {
    condition     = length(aws_ecr_repository.service) == 1 && length(aws_codebuild_project.service_image) == 1
    error_message = "dev gets the service repository and build project before any image exists"
  }
  assert {
    condition     = length(aws_lambda_function.service) == 0 && length(aws_lambda_permission.service_api) == 0
    error_message = "no service function without an image"
  }
  assert {
    condition     = aws_apigatewayv2_integration.chat.integration_uri == aws_lambda_function.chat.invoke_arn
    error_message = "without an image the API calls the zip chat function"
  }
  assert {
    condition     = output.service_image == "" && output.api_function == "aref-dev-chat"
    error_message = "outputs say the zip function serves the API"
  }
}

run "dev_switches_the_api_to_the_service_image" {
  command = apply
  variables {
    name              = "aref-dev"
    service_image_tag = "abc1234-feedbeef00"
  }
  override_resource {
    target = aws_lambda_function.service
    values = { invoke_arn = "arn:aws:apigateway:ap-south-1:lambda:path/2015-03-31/functions/arn:aws:lambda:ap-south-1:111122223333:function:aref-dev-service/invocations" }
  }
  assert {
    condition     = aws_apigatewayv2_integration.chat.integration_uri == aws_lambda_function.service[0].invoke_arn
    error_message = "the API calls the service function"
  }
  assert {
    condition     = aws_lambda_function.service[0].package_type == "Image" && endswith(aws_lambda_function.service[0].image_uri, ":abc1234-feedbeef00")
    error_message = "the service function runs this repository's tag"
  }
  assert {
    condition     = aws_lambda_function.service[0].environment[0].variables == aws_lambda_function.chat.environment[0].variables
    error_message = "the service gets exactly the zip function's environment"
  }
  assert {
    condition     = aws_lambda_function.service[0].role == aws_lambda_function.chat.role && aws_lambda_function.service[0].timeout == 29
    error_message = "same role (same rights), same 29 s limit"
  }
  assert {
    condition     = aws_lambda_function.chat.function_name == "aref-dev-chat"
    error_message = "the zip function stays: switching back is one variable"
  }
  assert {
    condition     = output.api_function == "aref-dev-service"
    error_message = "outputs say the service serves the API"
  }
}

run "prod_runs_dev_service_image_by_digest" {
  command = apply
  variables {
    name                   = "aref-prod"
    pipeline_build_enabled = false
    pipeline_image_tag     = ""
    pipeline_image_uri     = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-pipeline@sha256:0000000000000000000000000000000000000000000000000000000000000000"
    service_image_uri      = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-service@sha256:1111111111111111111111111111111111111111111111111111111111111111"
  }
  assert {
    condition     = length(aws_ecr_repository.service) == 0 && length(aws_codebuild_project.service_image) == 0
    error_message = "prod builds no service image"
  }
  assert {
    condition     = aws_lambda_function.service[0].image_uri == var.service_image_uri
    error_message = "prod runs exactly the digest it was given"
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.service_pull_shared[0].policy).Statement[0].Resource == "arn:aws:ecr:ap-south-1:111122223333:repository/aref-dev-service"
    error_message = "prod's chat role may pull from dev's service repository, and only that one"
  }
}

run "a_service_tag_is_not_a_digest" {
  command = plan
  variables {
    name              = "aref-prod"
    service_image_uri = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-service:latest"
  }
  expect_failures = [var.service_image_uri]
}

# ADR-0031: the page's headers and paths. The strict CSP comes from web/csp.json (the same file
# the web build's tests read), with Cognito's sign-in origin added to connect-src only; the
# report viewer has its own policy on its own path; the path function sits on the site only.
run "site_gets_the_strict_csp_and_the_path_function" {
  command = apply
  variables {
    name = "aref-dev"
  }
  assert {
    condition = (aws_cloudfront_response_headers_policy.site.security_headers_config[0].content_security_policy[0].content_security_policy
      == join("; ", [for d in jsondecode(file("../../../web/csp.json")).app :
    d == "connect-src 'self'" ? "connect-src 'self' https://${aws_cognito_user_pool_domain.web[0].domain}.auth.ap-south-1.amazoncognito.com" : d]))
    error_message = "the site CSP is web/csp.json's, with only the Cognito sign-in origin added to connect-src"
  }
  assert {
    condition     = aws_cloudfront_response_headers_policy.site.security_headers_config[0].content_security_policy[0].override
    error_message = "the CSP replaces any the origin sends"
  }
  assert {
    condition = (aws_cloudfront_response_headers_policy.site.security_headers_config[0].frame_options[0].frame_option == "SAMEORIGIN"
      && aws_cloudfront_response_headers_policy.site.security_headers_config[0].referrer_policy[0].referrer_policy == "strict-origin-when-cross-origin"
      && aws_cloudfront_response_headers_policy.site.security_headers_config[0].strict_transport_security[0].access_control_max_age_sec == 31536000
      && aws_cloudfront_response_headers_policy.site.security_headers_config[0].xss_protection[0].mode_block
    && aws_cloudfront_response_headers_policy.site.security_headers_config[0].content_type_options[0].override)
    error_message = "everything Managed-SecurityHeadersPolicy sent is still sent"
  }
  assert {
    condition     = aws_cloudfront_distribution.site.default_cache_behavior[0].response_headers_policy_id == aws_cloudfront_response_headers_policy.site.id
    error_message = "the site behaviour wears the strict policy"
  }
  assert {
    condition = (length(aws_cloudfront_distribution.site.default_cache_behavior[0].function_association) == 1
      && one(aws_cloudfront_distribution.site.default_cache_behavior[0].function_association).event_type == "viewer-request"
    && one(aws_cloudfront_distribution.site.default_cache_behavior[0].function_association).function_arn == aws_cloudfront_function.site_paths.arn)
    error_message = "the path function runs on the site behaviour, at viewer request"
  }
  assert {
    condition = (aws_cloudfront_function.site_paths.runtime == "cloudfront-js-2.0" && aws_cloudfront_function.site_paths.publish
    && aws_cloudfront_function.site_paths.code == file("../../cloudfront/site_paths.js"))
    error_message = "the function is published from infra/cloudfront/site_paths.js, the file node --test runs"
  }
  assert {
    condition     = [for b in aws_cloudfront_distribution.site.ordered_cache_behavior : b.path_pattern] == ["/api/*", "/report-frame.html"]
    error_message = "without the service image: /api/* and the report viewer only"
  }
  assert {
    condition = alltrue([for b in aws_cloudfront_distribution.site.ordered_cache_behavior :
    length(b.function_association) == 0 && length(b.lambda_function_association) == 0])
    error_message = "no function on /api/* or on the report viewer"
  }
  assert {
    condition     = aws_cloudfront_distribution.site.ordered_cache_behavior[0].response_headers_policy_id == data.aws_cloudfront_response_headers_policy.security.id
    error_message = "/api/* keeps the managed security headers, no page CSP"
  }
  assert {
    condition = (aws_cloudfront_distribution.site.ordered_cache_behavior[1].target_origin_id == "site"
      && aws_cloudfront_distribution.site.ordered_cache_behavior[1].response_headers_policy_id == aws_cloudfront_response_headers_policy.report_viewer.id
      && aws_cloudfront_response_headers_policy.report_viewer.security_headers_config[0].content_security_policy[0].content_security_policy
    == join("; ", jsondecode(file("../../../web/csp.json")).viewer))
    error_message = "the report viewer is served from the site with its own CSP, web/csp.json's viewer policy"
  }
  assert {
    condition     = startswith(aws_cloudfront_response_headers_policy.report_viewer.security_headers_config[0].content_security_policy[0].content_security_policy, "sandbox allow-scripts;")
    error_message = "the viewer is sandboxed (an opaque origin) by its own header"
  }
  assert {
    condition     = length(aws_lambda_function.agui) == 0 && length(aws_lambda_function_url.agui) == 0 && output.agui_function == "" && output.agui_url_host == ""
    error_message = "no streaming function without the service image"
  }
  assert {
    condition     = output.site_bucket == aws_s3_bucket.site.id && aws_s3_object.site_config.key == "config.json"
    error_message = "the deploy uploads to the site bucket; config.json stays a Terraform object"
  }
}

run "without_sign_in_the_csp_connects_to_the_site_only" {
  command = plan
  variables {
    name         = "aref-dev"
    auth_enabled = false
  }
  assert {
    condition     = strcontains(aws_cloudfront_response_headers_policy.site.security_headers_config[0].content_security_policy[0].content_security_policy, "connect-src 'self'; ")
    error_message = "no sign-in, no Cognito origin"
  }
}

# ADR-0031: the AG-UI stream. A second function from the SAME image, a function URL in
# RESPONSE_STREAM mode, and two behaviours before /api/* once the deploy passes the URL's host in.
run "agui_function_exists_but_is_not_routed_until_its_host_is_given" {
  command = apply
  variables {
    name              = "aref-dev"
    service_image_tag = "abc1234-feedbeef00"
  }
  assert {
    condition     = length(aws_lambda_function.agui) == 1 && output.agui_url_host == "mockurlid0123.lambda-url.ap-south-1.on.aws"
    error_message = "the function and its URL exist, and the stack says the URL's host"
  }
  assert {
    condition     = [for b in aws_cloudfront_distribution.site.ordered_cache_behavior : b.path_pattern] == ["/api/*", "/report-frame.html"]
    error_message = "no behaviour points at the URL until agui_origin_host is passed in"
  }
  assert {
    condition     = length([for o in aws_cloudfront_distribution.site.origin : o if o.origin_id == "agui"]) == 0
    error_message = "no agui origin yet"
  }
}

run "agui_streams_from_the_service_image_before_api" {
  command = apply
  variables {
    name              = "aref-dev"
    service_image_tag = "abc1234-feedbeef00"
    agui_origin_host  = "mockurlid0123.lambda-url.ap-south-1.on.aws"
  }
  assert {
    condition     = [for b in aws_cloudfront_distribution.site.ordered_cache_behavior : b.path_pattern] == ["/api/agui", "/api/me/agui", "/api/*", "/report-frame.html"]
    error_message = "the two AG-UI paths come before /api/* (the first match wins)"
  }
  assert {
    condition = alltrue([for b in slice(aws_cloudfront_distribution.site.ordered_cache_behavior, 0, 2) :
      b.target_origin_id == "agui" && b.cache_policy_id == data.aws_cloudfront_cache_policy.disabled.id
      && b.origin_request_policy_id == data.aws_cloudfront_origin_request_policy.all_but_host.id
      && b.response_headers_policy_id == data.aws_cloudfront_response_headers_policy.security.id
      && !b.compress && contains(b.allowed_methods, "POST") && b.viewer_protocol_policy == "https-only"
    && length(b.function_association) == 0])
    error_message = "AG-UI: the streaming origin, no cache, every header but Host, not compressed, the API's headers policy"
  }
  assert {
    condition = (aws_cloudfront_distribution.site.ordered_cache_behavior[2].target_origin_id == "api"
    && aws_cloudfront_distribution.site.ordered_cache_behavior[2].compress)
    error_message = "every other /api/* route stays on API Gateway, as before"
  }
  assert {
    condition = (one([for o in aws_cloudfront_distribution.site.origin : o.domain_name if o.origin_id == "agui"]) == "mockurlid0123.lambda-url.ap-south-1.on.aws"
      && one(flatten([for o in aws_cloudfront_distribution.site.origin : [for h in o.custom_header : h.value if h.name == "x-origin-verify"] if o.origin_id == "agui"])) == random_password.origin.result
    && one(flatten([for o in aws_cloudfront_distribution.site.origin : [for h in o.custom_header : h.value if h.name == "x-origin-verify"] if o.origin_id == "api"])) == random_password.origin.result)
    error_message = "the agui origin is the function URL and carries the same secret header as the API origin"
  }
  assert {
    condition     = one(flatten([for o in aws_cloudfront_distribution.site.origin : [for c in o.custom_origin_config : c.origin_read_timeout == 60 && c.origin_protocol_policy == "https-only"] if o.origin_id == "agui"]))
    error_message = "60 s between chunks (the stream sends one every 5 s), HTTPS only"
  }
  assert {
    condition     = aws_lambda_function_url.agui[0].invoke_mode == "RESPONSE_STREAM" && aws_lambda_function_url.agui[0].authorization_type == "NONE"
    error_message = "the URL streams; its gate is the secret header the service checks"
  }
  assert {
    condition = (aws_lambda_permission.agui_url[0].action == "lambda:InvokeFunctionUrl" && aws_lambda_permission.agui_url[0].principal == "*"
    && aws_lambda_permission.agui_url[0].function_url_auth_type == "NONE")
    error_message = "the URL may be called (the service refuses calls without the secret)"
  }
  assert {
    condition = (aws_lambda_function.agui[0].image_uri == aws_lambda_function.service[0].image_uri
      && aws_lambda_function.agui[0].role == aws_lambda_function.service[0].role
      && aws_lambda_function.agui[0].memory_size == aws_lambda_function.service[0].memory_size
    && aws_lambda_function.agui[0].package_type == "Image")
    error_message = "the same image, role and memory as the service function"
  }
  assert {
    condition = (alltrue([for k, v in aws_lambda_function.service[0].environment[0].variables : aws_lambda_function.agui[0].environment[0].variables[k] == v || k == "MODEL_READ_TIMEOUT_S"])
      && length(aws_lambda_function.agui[0].environment[0].variables) == length(aws_lambda_function.service[0].environment[0].variables) + 1
      && aws_lambda_function.agui[0].environment[0].variables["AWS_LWA_INVOKE_MODE"] == "response_stream"
    && !contains(keys(aws_lambda_function.service[0].environment[0].variables), "AWS_LWA_INVOKE_MODE"))
    error_message = "the same environment (same secret, budget, tables, sign-in) plus the adapter's streaming mode; the API's function stays buffered"
  }
  assert {
    condition     = aws_lambda_function.agui[0].reserved_concurrent_executions == 5 && aws_lambda_function.agui[0].timeout == 120
    error_message = "capped at 5 streams at once (reserved, not provisioned), 120 s per stream"
  }
  assert {
    condition     = aws_apigatewayv2_integration.chat.integration_uri == aws_lambda_function.service[0].invoke_arn
    error_message = "API Gateway still calls the service function"
  }
  assert {
    condition     = output.agui_function == "aref-dev-agui"
    error_message = "the deploy finds the streaming function by this output"
  }
}

run "a_stray_agui_host_routes_nothing_without_the_function" {
  command = plan
  variables {
    name             = "aref-dev"
    agui_origin_host = "mockurlid0123.lambda-url.ap-south-1.on.aws"
  }
  assert {
    condition     = length([for o in aws_cloudfront_distribution.site.origin : o if o.origin_id == "agui"]) == 0
    error_message = "no service image, no function: the host alone adds no origin"
  }
}

run "agui_host_must_be_a_function_url" {
  command = plan
  variables {
    name             = "aref-dev"
    agui_origin_host = "https://mockurlid0123.lambda-url.ap-south-1.on.aws/"
  }
  expect_failures = [var.agui_origin_host]
}

run "prod_streams_from_dev_service_image_by_digest" {
  command = apply
  variables {
    name                   = "aref-prod"
    pipeline_build_enabled = false
    pipeline_image_tag     = ""
    pipeline_image_uri     = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-pipeline@sha256:0000000000000000000000000000000000000000000000000000000000000000"
    service_image_uri      = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-service@sha256:1111111111111111111111111111111111111111111111111111111111111111"
    agui_origin_host       = "mockurlid0123.lambda-url.ap-south-1.on.aws"
  }
  assert {
    condition     = aws_lambda_function.agui[0].image_uri == var.service_image_uri && aws_lambda_function.agui[0].function_name == "aref-prod-agui"
    error_message = "prod streams from exactly the digest dev ran"
  }
  assert {
    condition     = [for b in aws_cloudfront_distribution.site.ordered_cache_behavior : b.path_pattern] == ["/api/agui", "/api/me/agui", "/api/*", "/report-frame.html"]
    error_message = "prod gets the same behaviours, in the same order"
  }
}

# ADR-0035: investigations need two environment values on every function that runs the chat
# core, and the planner's model on the shared role, granted once (the graph route's fallback is
# the same model by default). The kill switch is an environment change only.
run "investigate_on_by_default_on_every_chat_function" {
  command = plan
  variables {
    name              = "aref-dev"
    service_image_tag = "abc1234-feedbeef00"
  }
  assert {
    condition = alltrue([for f in [aws_lambda_function.chat, aws_lambda_function.service[0], aws_lambda_function.agui[0]] :
    f.environment[0].variables["INVESTIGATE_ENABLED"] == "1" && f.environment[0].variables["PLANNER_MODEL"] == "deepseek.v3.2"])
    error_message = "the chat, service and AG-UI functions all carry INVESTIGATE_ENABLED=1 and PLANNER_MODEL"
  }
  assert {
    condition     = one([for s in data.aws_iam_policy_document.chat_investigate.statement : s.resources if s.sid == "InvestigationPlannerModel"]) == toset(["arn:aws:bedrock:ap-south-1::foundation-model/deepseek.v3.2"])
    error_message = "without the graph route, the role gets the planner's model, and only that model"
  }
}

run "investigate_planner_model_granted_once_with_the_graph" {
  command = plan
  variables {
    name        = "aref-dev"
    kg_graph_id = "g-abc123"
  }
  assert {
    condition     = length(data.aws_iam_policy_document.chat_investigate.statement) == 0
    error_message = "the graph route's fallback already grants deepseek.v3.2: no second statement"
  }
}

run "investigate_planner_mode_can_go_back" {
  command = plan
  variables {
    name         = "aref-dev"
    planner_mode = "always"
  }
  assert {
    condition     = aws_lambda_function.chat.environment[0].variables["INVESTIGATE_PLANNER"] == "always"
    error_message = "planner_mode reaches the functions as INVESTIGATE_PLANNER"
  }
}

run "investigate_planner_mode_must_be_known" {
  command = plan
  variables {
    name         = "aref-dev"
    planner_mode = "sometimes"
  }
  expect_failures = [var.planner_mode]
}

run "investigate_kill_switch" {
  command = plan
  variables {
    name                = "aref-dev"
    investigate_enabled = false
  }
  assert {
    condition     = aws_lambda_function.chat.environment[0].variables["INVESTIGATE_ENABLED"] == "0"
    error_message = "the kill switch sets INVESTIGATE_ENABLED=0"
  }
  assert {
    condition     = length(data.aws_iam_policy_document.chat_investigate.statement) == 0
    error_message = "switched off, the planner's model is not granted for investigations"
  }
}

# ADR-0036: the demand-planning agent. Two functions from the PIPELINE image (each overrides the
# command), a task table, a resource server with four scopes, the sales assistant's machine
# client and the demand-planner group, on the existing pool. Only with the pipeline image and
# sign-in. The kill switch is an environment change only: every resource stays.
run "demand_agent_on_dev" {
  command = apply
  variables {
    name                 = "aref-dev"
    service_image_tag    = "abc1234-feedbeef00"
    permissions_boundary = "aref-workload-boundary"
  }
  assert {
    condition = (aws_lambda_function.demand[0].function_name == "aref-dev-demand"
      && aws_lambda_function.demand_worker[0].function_name == "aref-dev-demand-worker"
      && aws_dynamodb_table.demand_tasks[0].name == "aref-dev-demand-tasks"
    && aws_iam_role.demand[0].name == "aref-dev-demand" && aws_iam_role.demand_worker[0].name == "aref-dev-demand-worker")
    error_message = "the names the design fixed: aref-dev-demand, -demand-worker, -demand-tasks"
  }
  assert {
    condition = alltrue([for f in [aws_lambda_function.demand[0], aws_lambda_function.demand_worker[0]] :
      f.package_type == "Image" && f.image_uri == aws_lambda_function.pipeline[0].image_uri
    && tolist(f.architectures) == tolist(["arm64"])])
    error_message = "both run the pipeline's own image, on arm64"
  }
  assert {
    condition = (tolist(aws_lambda_function.demand[0].image_config[0].command) == tolist(["demand_agent.lambda_front.handler"])
    && tolist(aws_lambda_function.demand_worker[0].image_config[0].command) == tolist(["demand_agent.worker.handler"]))
    error_message = "each function overrides the image command with its own handler"
  }
  assert {
    condition = (aws_lambda_function.demand[0].memory_size == 1024 && aws_lambda_function.demand[0].timeout == 30
      && aws_lambda_function.demand_worker[0].memory_size == 3008 && aws_lambda_function.demand_worker[0].timeout == 600
    && aws_lambda_function.demand_worker[0].ephemeral_storage[0].size == 1024)
    error_message = "front door 1024 MB / 30 s; worker 3008 MB (two CPUs), 600 s, 1 GB of /tmp"
  }
  assert {
    condition     = aws_lambda_function_event_invoke_config.demand_worker[0].maximum_retry_attempts == 0
    error_message = "AWS never retries the worker; the code does its own single retry"
  }
  assert {
    condition = (toset(keys(aws_lambda_function.demand[0].environment[0].variables)) == toset(["DEMAND_TABLE", "DEMAND_WORKER_FUNCTION",
      "AUTH_ISSUER", "AUTH_CLIENT_ID", "DEMAND_AGENT_CLIENT_ID", "DEMAND_RESOURCE", "DEMAND_TOKEN_URL", "DEMAND_DAILY_CAP", "PYTHONIOENCODING",
      "AR_ENV", "AR_TRACE_EXPORT", "AR_METRICS_NAMESPACE"])
      && aws_lambda_function.demand[0].environment[0].variables["DEMAND_TABLE"] == "aref-dev-demand-tasks"
      && aws_lambda_function.demand[0].environment[0].variables["DEMAND_WORKER_FUNCTION"] == "aref-dev-demand-worker"
      && aws_lambda_function.demand[0].environment[0].variables["AUTH_CLIENT_ID"] == aws_cognito_user_pool_client.web[0].id
      && aws_lambda_function.demand[0].environment[0].variables["DEMAND_AGENT_CLIENT_ID"] == aws_cognito_user_pool_client.sales_assistant[0].id
      && aws_lambda_function.demand[0].environment[0].variables["DEMAND_RESOURCE"] == "aref-dev-demand"
      && aws_lambda_function.demand[0].environment[0].variables["DEMAND_TOKEN_URL"] == "${output.sign_in_domain}/oauth2/token"
    && aws_lambda_function.demand[0].environment[0].variables["DEMAND_DAILY_CAP"] == "40")
    error_message = "the front door's environment is exactly the design's plus the observability settings, and never its own URL (a cycle)"
  }
  assert {
    condition = (toset(keys(aws_lambda_function.demand_worker[0].environment[0].variables)) == toset(["DEMAND_TABLE", "ARTIFACTS_BUCKET",
      "DATA_KEY", "FORECAST_KEY", "DEMAND_MODEL", "WORK_DIR", "PYTHONIOENCODING", "AR_ENV", "AR_TRACE_EXPORT", "AR_METRICS_NAMESPACE"])
      && aws_lambda_function.demand_worker[0].environment[0].variables["DEMAND_MODEL"] == "google.gemma-3-12b-it"
    && aws_lambda_function.demand_worker[0].environment[0].variables["WORK_DIR"] == "/tmp/demand")
    error_message = "the worker's environment is exactly the design's plus the observability settings"
  }
  assert {
    condition     = aws_lambda_function_url.demand[0].authorization_type == "NONE" && aws_lambda_permission.demand_url[0].function_url_auth_type == "NONE" && aws_lambda_permission.demand_url[0].action == "lambda:InvokeFunctionUrl"
    error_message = "a public URL (the card is public; the code checks every task call's token)"
  }
  assert {
    condition = (aws_dynamodb_table.demand_tasks[0].billing_mode == "PAY_PER_REQUEST" && aws_dynamodb_table.demand_tasks[0].hash_key == "pk"
      && aws_dynamodb_table.demand_tasks[0].range_key == "sk" && aws_dynamodb_table.demand_tasks[0].ttl[0].attribute_name == "ttl"
    && aws_dynamodb_table.demand_tasks[0].ttl[0].enabled)
    error_message = "on demand (nothing billed for requests while idle), pk/sk, items expire by ttl"
  }
  assert {
    condition = (aws_iam_role.demand[0].permissions_boundary == "arn:aws:iam::111122223333:policy/aref-workload-boundary"
    && aws_iam_role.demand_worker[0].permissions_boundary == aws_iam_role.demand[0].permissions_boundary)
    error_message = "both new roles wear the boundary"
  }
  assert {
    condition = (toset(flatten([for s in jsondecode(aws_iam_role_policy.demand[0].policy).Statement : s.Action if s.Sid == "TaskTableItems"]))
      == toset(["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Query", "dynamodb:ConditionCheckItem"])
      && one([for s in jsondecode(aws_iam_role_policy.demand[0].policy).Statement : s.Resource if s.Sid == "StartTheWorker"]) == aws_lambda_function.demand_worker[0].arn
    && length(jsondecode(aws_iam_role_policy.demand[0].policy).Statement) == 3)
    error_message = "the front door: items on its table (no Scan, no admin), invoke the worker, its own logs; nothing else"
  }
  assert {
    condition = (toset(one([for s in jsondecode(aws_iam_role_policy.demand_worker[0].policy).Statement : s.Resource if s.Sid == "ReadWarehouseAndForecastStore"]))
      == toset(["arn:aws:s3:::mock/data/adventureworks.sqlite", "arn:aws:s3:::mock/forecast/forecast_store.sqlite"])
      && one([for s in jsondecode(aws_iam_role_policy.demand_worker[0].policy).Statement : s.Resource if s.Sid == "OneModelInRegion"]) == "arn:aws:bedrock:ap-south-1::foundation-model/google.gemma-3-12b-it"
    && !strcontains(aws_iam_role_policy.demand_worker[0].policy, "dynamodb:Scan") && !strcontains(aws_iam_role_policy.demand[0].policy, "dynamodb:Scan"))
    error_message = "the worker reads exactly the warehouse and the forecast store, and calls one model"
  }
  assert {
    condition     = length(aws_iam_role_policy.demand_pull_shared) == 0 && length(aws_iam_role_policy.demand_worker_pull_shared) == 0
    error_message = "dev pulls from its own repository; no extra pull right"
  }
  assert {
    condition = (aws_cognito_resource_server.demand[0].identifier == "aref-dev-demand"
      && toset([for s in aws_cognito_resource_server.demand[0].scope : s.scope_name]) == toset(["review.request", "review.request.tower", "review.read", "review.sign"])
    && aws_cognito_user_pool.users[0].user_pool_tier == "LITE")
    error_message = "one resource server, four scopes, and the pool stays on LITE"
  }
  assert {
    condition = (aws_cognito_user_pool_client.sales_assistant[0].name == "aref-dev-sales-assistant"
      && aws_cognito_user_pool_client.sales_assistant[0].generate_secret
      && tolist(aws_cognito_user_pool_client.sales_assistant[0].allowed_oauth_flows) == tolist(["client_credentials"])
      && toset(aws_cognito_user_pool_client.sales_assistant[0].allowed_oauth_scopes) == toset(["aref-dev-demand/review.request", "aref-dev-demand/review.request.tower", "aref-dev-demand/review.read", "aref-dev-demand/review.sign"])
      && tolist(aws_cognito_user_pool_client.sales_assistant[0].explicit_auth_flows) == tolist(["ALLOW_REFRESH_TOKEN_AUTH"])
      && aws_cognito_user_pool_client.sales_assistant[0].access_token_validity == 60
    && aws_cognito_user_pool_client.sales_assistant[0].enable_token_revocation)
    error_message = "the machine client: a secret, client_credentials only, the four scopes, no user sign-in, 60-minute tokens"
  }
  assert {
    condition     = aws_cognito_user_group.demand_planner[0].name == "demand-planner" && output.demand_planner_group == "demand-planner"
    error_message = "the demand-planner group"
  }
  assert {
    condition = alltrue([for f in [aws_lambda_function.chat, aws_lambda_function.service[0], aws_lambda_function.agui[0]] :
      f.environment[0].variables["DEMAND_ENABLED"] == "1"
      && f.environment[0].variables["DEMAND_AGENT_URL"] == "https://mockurlid0123.lambda-url.ap-south-1.on.aws"
      && f.environment[0].variables["DEMAND_TOKEN_URL"] == "${output.sign_in_domain}/oauth2/token"
      && f.environment[0].variables["DEMAND_CLIENT_ID"] == aws_cognito_user_pool_client.sales_assistant[0].id
      && f.environment[0].variables["DEMAND_CLIENT_SECRET"] == aws_cognito_user_pool_client.sales_assistant[0].client_secret
    && f.environment[0].variables["DEMAND_RESOURCE"] == "aref-dev-demand"])
    error_message = "the chat, service and AG-UI functions know where the agent is (URL without the trailing slash) and how to get a token"
  }
  assert {
    condition = (toset(keys(aws_apigatewayv2_route.demand_public)) == toset(["GET /api/reviews", "GET /api/reviews/{id}"])
    && alltrue([for r in aws_apigatewayv2_route.demand_public : r.authorization_type != "JWT" && r.authorizer_id == null && r.target == "integrations/${aws_apigatewayv2_integration.chat.id}"]))
    error_message = "two public review routes on the same integration, no authorizer"
  }
  assert {
    condition = (toset(keys(aws_apigatewayv2_route.demand_signed_in)) == toset(["POST /api/me/reviews", "GET /api/me/reviews",
      "GET /api/me/reviews/{id}", "POST /api/me/reviews/{id}/decision"])
      && alltrue([for r in aws_apigatewayv2_route.demand_signed_in : r.authorization_type == "JWT" && r.authorizer_id == aws_apigatewayv2_authorizer.jwt[0].id
    && r.target == "integrations/${aws_apigatewayv2_integration.chat.id}"]))
    error_message = "four signed-in review routes behind the JWT authorizer"
  }
  assert {
    condition = (output.demand_agent_url == "https://mockurlid0123.lambda-url.ap-south-1.on.aws"
      && output.demand_agent_card_url == "https://mockurlid0123.lambda-url.ap-south-1.on.aws/.well-known/agent-card.json"
      && output.demand_function == "aref-dev-demand" && output.demand_worker_function == "aref-dev-demand-worker"
    && output.demand_table == "aref-dev-demand-tasks" && output.demand_enabled)
    error_message = "the outputs the deploy and the smoke test read"
  }
}

run "demand_kill_switch_changes_the_environment_only" {
  command = plan
  variables {
    name           = "aref-dev"
    demand_enabled = false
  }
  assert {
    condition     = aws_lambda_function.chat.environment[0].variables["DEMAND_ENABLED"] == "0" && !output.demand_enabled
    error_message = "the kill switch sets DEMAND_ENABLED=0"
  }
  assert {
    condition = (length(aws_lambda_function.demand) == 1 && length(aws_lambda_function.demand_worker) == 1
      && length(aws_dynamodb_table.demand_tasks) == 1 && length(aws_cognito_user_pool_client.sales_assistant) == 1
      && length(aws_cognito_resource_server.demand) == 1 && length(aws_cognito_user_group.demand_planner) == 1
    && length(aws_apigatewayv2_route.demand_public) == 2 && length(aws_apigatewayv2_route.demand_signed_in) == 4)
    error_message = "switched off, every resource stays: a deploy never deletes (plan_guard.py)"
  }
}

run "demand_agent_needs_sign_in" {
  command = plan
  variables {
    name         = "aref-dev"
    auth_enabled = false
  }
  assert {
    condition     = aws_lambda_function.chat.environment[0].variables["DEMAND_ENABLED"] == "0" && !contains(keys(aws_lambda_function.chat.environment[0].variables), "DEMAND_AGENT_URL")
    error_message = "no sign-in: DEMAND_ENABLED=0 and nothing else"
  }
  assert {
    condition = (length(aws_lambda_function.demand) == 0 && length(aws_lambda_function.demand_worker) == 0 && length(aws_dynamodb_table.demand_tasks) == 0
      && length(aws_cognito_resource_server.demand) == 0 && length(aws_apigatewayv2_route.demand_signed_in) == 0
    && output.demand_agent_url == "" && output.demand_agent_card_url == "" && output.demand_function == "")
    error_message = "no sign-in: no demand resource at all, empty outputs"
  }
}

run "demand_agent_needs_the_pipeline_image" {
  command = plan
  variables {
    name               = "aref-dev"
    pipeline_image_tag = ""
  }
  assert {
    condition     = length(aws_lambda_function.demand) == 0 && length(aws_cognito_user_pool_client.sales_assistant) == 0 && length(aws_apigatewayv2_route.demand_public) == 0
    error_message = "no image: no demand resource"
  }
  assert {
    condition     = aws_lambda_function.chat.environment[0].variables["DEMAND_ENABLED"] == "0" && !contains(keys(aws_lambda_function.chat.environment[0].variables), "DEMAND_CLIENT_SECRET")
    error_message = "no image: DEMAND_ENABLED=0"
  }
}

run "prod_demand_agent_runs_dev_image_by_digest" {
  command = apply
  variables {
    name                   = "aref-prod"
    pipeline_build_enabled = false
    pipeline_image_tag     = ""
    pipeline_image_uri     = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-pipeline@sha256:0000000000000000000000000000000000000000000000000000000000000000"
    permissions_boundary   = "aref-workload-boundary"
  }
  assert {
    condition = (aws_lambda_function.demand[0].image_uri == var.pipeline_image_uri && aws_lambda_function.demand_worker[0].image_uri == var.pipeline_image_uri
    && aws_lambda_function.demand[0].function_name == "aref-prod-demand")
    error_message = "prod's agent runs exactly the digest dev ran"
  }
  assert {
    condition = (jsondecode(aws_iam_role_policy.demand_pull_shared[0].policy).Statement[0].Resource == "arn:aws:ecr:ap-south-1:111122223333:repository/aref-dev-pipeline"
    && jsondecode(aws_iam_role_policy.demand_worker_pull_shared[0].policy).Statement[0].Resource == "arn:aws:ecr:ap-south-1:111122223333:repository/aref-dev-pipeline")
    error_message = "both prod roles may pull from dev's pipeline repository, and only that one"
  }
  assert {
    condition     = aws_cognito_resource_server.demand[0].identifier == "aref-prod-demand" && aws_cognito_user_pool_client.sales_assistant[0].name == "aref-prod-sales-assistant"
    error_message = "prod's own resource server and machine client"
  }
}

run "demand_model_must_be_a_model_id" {
  command = plan
  variables {
    name         = "aref-dev"
    demand_model = "Gemma 3"
  }
  expect_failures = [var.demand_model]
}

# ADR-0037: observability. Every function that answers a person carries AR_ENV, the trace
# export ("log": JSON lines on stdout, no new permission) and the metrics namespace; the pipeline
# and MCP functions do not. Every entry point has an error alarm; the /api alarm keeps its name
# (its identity) and reads the service function and the HTTP API once the service serves /api.
run "observability_on_every_function_that_answers_and_every_entry_point_alarmed" {
  command = apply
  variables {
    name               = "aref-dev"
    release            = "release-abc1234"
    service_image_tag  = "abc1234-feedbeef00"
    mcp_lambda_enabled = true
  }
  assert {
    condition = alltrue([for f in [aws_lambda_function.chat, aws_lambda_function.service[0], aws_lambda_function.agui[0],
      aws_lambda_function.report[0], aws_lambda_function.demand[0], aws_lambda_function.demand_worker[0]] :
      f.environment[0].variables["AR_TRACE_EXPORT"] == "log" && f.environment[0].variables["AR_ENV"] == "aref-dev"
      && f.environment[0].variables["AR_RELEASE"] == "release-abc1234"
    && f.environment[0].variables["AR_METRICS_NAMESPACE"] == "Aref"])
    error_message = "the chat, service, AG-UI, report, demand and demand-worker functions trace to their log and name their environment"
  }
  assert {
    condition = alltrue([for f in [aws_lambda_function.pipeline[0], aws_lambda_function.mcp[0]] :
    length([for k in keys(f.environment[0].variables) : k if startswith(k, "AR_")]) == 0])
    error_message = "the pipeline and MCP functions get no observability setting"
  }
  assert {
    condition = (aws_cloudwatch_metric_alarm.chat_errors.alarm_name == "aref-dev-chat-errors"
      && aws_cloudwatch_metric_alarm.chat_errors.metric_name == null && aws_cloudwatch_metric_alarm.chat_errors.namespace == null
    && length(aws_cloudwatch_metric_alarm.chat_errors.metric_query) == 3)
    error_message = "the /api alarm keeps its name and reads metric math, not one metric"
  }
  assert {
    condition = (one([for q in aws_cloudwatch_metric_alarm.chat_errors.metric_query : q.expression if q.return_data == true]) == "fn_errors + api_5xx"
      && one(flatten([for q in aws_cloudwatch_metric_alarm.chat_errors.metric_query : [for m in q.metric : m.dimensions["FunctionName"] if m.metric_name == "Errors" && m.namespace == "AWS/Lambda"]])) == "aref-dev-service"
    && one(flatten([for q in aws_cloudwatch_metric_alarm.chat_errors.metric_query : [for m in q.metric : m.dimensions["ApiId"] if m.metric_name == "5xx" && m.namespace == "AWS/ApiGateway"]])) == aws_apigatewayv2_api.api.id)
    error_message = "the /api alarm = the service function's Errors + the HTTP API's 5xx"
  }
  assert {
    condition = alltrue([for a in [aws_cloudwatch_metric_alarm.chat_errors, aws_cloudwatch_metric_alarm.stream_errors[0],
      aws_cloudwatch_metric_alarm.demand_errors[0], aws_cloudwatch_metric_alarm.demand_worker_errors[0],
      aws_cloudwatch_metric_alarm.report_failures[0]] :
      a.threshold == 1 && a.evaluation_periods == 1 && a.comparison_operator == "GreaterThanOrEqualToThreshold"
      && a.treat_missing_data == "notBreaching" && a.alarm_actions == toset([aws_sns_topic.alarms.arn])
    && alltrue([for q in a.metric_query : alltrue([for m in q.metric : m.period == 300 && m.stat == "Sum"])])])
    error_message = "every error alarm: 1 or more in 5 minutes, no traffic is not an error, to the alarms topic"
  }
  assert {
    condition = (aws_cloudwatch_metric_alarm.stream_errors[0].alarm_name == "aref-dev-stream-errors"
      && toset(flatten([for q in aws_cloudwatch_metric_alarm.stream_errors[0].metric_query : [for m in q.metric : "${m.metric_name}=${m.dimensions["FunctionName"]}"]]))
      == toset(["Errors=aref-dev-agui", "Url5xxCount=aref-dev-agui"])
      && aws_cloudwatch_metric_alarm.demand_errors[0].alarm_name == "aref-dev-demand-errors"
      && toset(flatten([for q in aws_cloudwatch_metric_alarm.demand_errors[0].metric_query : [for m in q.metric : "${m.metric_name}=${m.dimensions["FunctionName"]}"]]))
    == toset(["Errors=aref-dev-demand", "Url5xxCount=aref-dev-demand"]))
    error_message = "the stream and the demand front door: function Errors + function URL 5xx"
  }
  assert {
    condition = (aws_cloudwatch_metric_alarm.demand_worker_errors[0].alarm_name == "aref-dev-demand-worker-errors"
      && aws_cloudwatch_metric_alarm.demand_worker_errors[0].metric_name == "Errors"
    && aws_cloudwatch_metric_alarm.demand_worker_errors[0].dimensions["FunctionName"] == "aref-dev-demand-worker")
    error_message = "the demand worker: its Lambda Errors"
  }
  assert {
    condition = (aws_cloudwatch_metric_alarm.report_failures[0].alarm_name == "aref-dev-report-failures"
      && one([for q in aws_cloudwatch_metric_alarm.report_failures[0].metric_query : q.expression if q.return_data == true]) == "fn_errors + runs"
      && toset(flatten([for q in aws_cloudwatch_metric_alarm.report_failures[0].metric_query : [for m in q.metric : "${m.namespace}/${m.metric_name}"]]))
    == toset(["AWS/Lambda/Errors", "Aref/ReportFailures"]))
    error_message = "the report alarm: the function's Errors + the runs it ended as failed"
  }
  assert {
    condition = (aws_lambda_function.service[0].environment[0].variables["MODEL_READ_TIMEOUT_S"] == "12"
      && aws_lambda_function.service[0].environment[0].variables["MODEL_ATTEMPTS"] == "2" && aws_lambda_function.service[0].timeout == 29
      && aws_lambda_function.agui[0].environment[0].variables["MODEL_READ_TIMEOUT_S"] == "25"
    && aws_lambda_function.report[0].environment[0].variables["MODEL_READ_TIMEOUT_S"] == "45")
    error_message = "two tries of one model call end before the function does"
  }
  assert {
    condition = alltrue([for f in [aws_lambda_function.service[0], aws_lambda_function.agui[0]] :
    f.environment[0].variables["CHAT_TEAM_DAILY_CALLS"] == "500" && f.environment[0].variables["CHAT_DAILY_USD"] == "0.1" && f.environment[0].variables["DAILY_USD_CAP"] == "0.3"])
    error_message = "the signed-in chat has one daily question limit for everybody together, and the one dollar cap"
  }
  assert {
    condition     = aws_cognito_user_group.finance[0].name == "finance"
    error_message = "the group named by the finance folder in specs/documents.yaml"
  }
  assert {
    condition = (aws_cloudwatch_metric_alarm.budget_near_cap[0].alarm_name == "aref-dev-budget-near-cap"
      && aws_cloudwatch_metric_alarm.budget_near_cap[0].namespace == "Aref" && aws_cloudwatch_metric_alarm.budget_near_cap[0].metric_name == "Answers"
      && aws_cloudwatch_metric_alarm.budget_near_cap[0].dimensions == tomap({ Environment = "aref-dev" })
      && aws_cloudwatch_metric_alarm.budget_near_cap[0].period == 86400 && aws_cloudwatch_metric_alarm.budget_near_cap[0].statistic == "Sum"
      && aws_cloudwatch_metric_alarm.budget_near_cap[0].threshold == 240
    && try(length(aws_cloudwatch_metric_alarm.budget_near_cap[0].ok_actions), 0) == 0)
    error_message = "the budget alarm: a day's Answers >= 80% of daily_call_cap (300), one mail, no OK mail"
  }
  assert {
    condition = alltrue([for t in [aws_dynamodb_table.budget, aws_dynamodb_table.state[0], aws_dynamodb_table.checkpoints[0],
    aws_dynamodb_table.demand_tasks[0]] : t.point_in_time_recovery[0].enabled])
    error_message = "point-in-time recovery on all four tables"
  }
}

run "chat_errors_watches_the_zip_function_until_the_service_exists" {
  command = plan
  variables {
    name = "aref-dev"
  }
  assert {
    condition = (aws_cloudwatch_metric_alarm.chat_errors.alarm_name == "aref-dev-chat-errors"
      && aws_cloudwatch_metric_alarm.chat_errors.namespace == "AWS/Lambda" && aws_cloudwatch_metric_alarm.chat_errors.metric_name == "Errors"
      && aws_cloudwatch_metric_alarm.chat_errors.dimensions == tomap({ FunctionName = "aref-dev-chat" })
    && length(aws_cloudwatch_metric_alarm.chat_errors.metric_query) == 0)
    error_message = "without the service function the /api alarm reads the zip chat function, as it always did"
  }
  assert {
    condition     = length(aws_cloudwatch_metric_alarm.stream_errors) == 0
    error_message = "no stream function, no stream alarm"
  }
}

run "trace_export_off_and_no_metrics" {
  command = plan
  variables {
    name              = "aref-prod"
    trace_export      = "off"
    metrics_namespace = ""
  }
  assert {
    condition = (aws_lambda_function.chat.environment[0].variables["AR_ENV"] == "aref-prod"
      && !contains(keys(aws_lambda_function.chat.environment[0].variables), "AR_TRACE_EXPORT")
    && !contains(keys(aws_lambda_function.chat.environment[0].variables), "AR_METRICS_NAMESPACE"))
    error_message = "off: no AR_TRACE_EXPORT and no metrics namespace; AR_ENV stays"
  }
  assert {
    condition     = length(aws_cloudwatch_metric_alarm.budget_near_cap) == 0 && aws_cloudwatch_metric_alarm.chat_errors.alarm_name == "aref-prod-chat-errors"
    error_message = "no metrics, no budget alarm; the /api alarm stays"
  }
}

run "trace_export_must_be_a_known_route" {
  command = plan
  variables {
    name         = "aref-dev"
    trace_export = "xray"
  }
  expect_failures = [var.trace_export]
}

run "metrics_namespace_may_not_be_aws_reserved" {
  command = plan
  variables {
    name              = "aref-dev"
    metrics_namespace = "AWS/Lambda"
  }
  expect_failures = [var.metrics_namespace]
}

run "dashboard_reads_every_function_the_alarms_and_the_slowest_answers" {
  command = apply
  variables {
    name               = "aref-dev"
    service_image_tag  = "abc1234-feedbeef00"
    mcp_lambda_enabled = true
  }
  assert {
    condition     = aws_cloudwatch_dashboard.overview[0].dashboard_name == "aref-dev-overview"
    error_message = "one dashboard, named so the deploy role may manage it (aref-dev-*)"
  }
  assert {
    condition = (length(jsondecode(aws_cloudwatch_dashboard.overview[0].dashboard_body).widgets) == 8
      && [for w in jsondecode(aws_cloudwatch_dashboard.overview[0].dashboard_body).widgets : w.type]
    == ["metric", "metric", "metric", "metric", "metric", "alarm", "log", "log"])
    error_message = "three answer widgets, two function widgets, the alarms, the slowest answers, the agents"
  }
  assert {
    condition = toset([for m in jsondecode(aws_cloudwatch_dashboard.overview[0].dashboard_body).widgets[3].properties.metrics : m[3]]) == toset([
    "aref-dev-service", "aref-dev-agui", "aref-dev-demand", "aref-dev-demand-worker", "aref-dev-report", "aref-dev-pipeline"])
    error_message = "every function of the environment that runs: the service (not the old zip chat), the stream, both demand functions, report, pipeline"
  }
  assert {
    condition = alltrue([for m in slice(jsondecode(aws_cloudwatch_dashboard.overview[0].dashboard_body).widgets, 0, 3) :
    alltrue([for x in m.properties.metrics : x[0] == "Aref" && x[2] == "Environment" && x[3] == "aref-dev"])])
    error_message = "the answer widgets read the Aref namespace with the environment's own dimension (AR_ENV)"
  }
  assert {
    condition     = toset([for r in aws_apigatewayv2_route.ops : r.route_key]) == toset(["GET /api/ops", "GET /api/ops/trace/{key}"])
    error_message = "the public Operations page's two read-only routes reach the service"
  }
  assert {
    condition     = length(jsondecode(aws_cloudwatch_dashboard.overview[0].dashboard_body).widgets[5].properties.alarms) == 9
    error_message = "the alarms widget shows all nine alarms"
  }
  assert {
    condition = (strcontains(jsondecode(aws_cloudwatch_dashboard.overview[0].dashboard_body).widgets[6].properties.query, "SOURCE '/aws/lambda/aref-dev-service' | SOURCE '/aws/lambda/aref-dev-agui'")
      && strcontains(jsondecode(aws_cloudwatch_dashboard.overview[0].dashboard_body).widgets[6].properties.query, "filter event = \"answer_metrics\"")
    && strcontains(jsondecode(aws_cloudwatch_dashboard.overview[0].dashboard_body).widgets[6].properties.query, "trace_id"))
    error_message = "the slowest answers come from both answering log groups, each with its trace id"
  }
}

run "dashboard_without_metrics_or_switched_off" {
  command = apply
  variables {
    name              = "aref-dev"
    service_image_tag = "abc1234-feedbeef00"
    metrics_namespace = ""
  }
  assert {
    condition     = [for w in jsondecode(aws_cloudwatch_dashboard.overview[0].dashboard_body).widgets : w.type] == ["metric", "metric", "alarm", "log", "log"]
    error_message = "no answer metrics: no answer widgets, the rest stays"
  }
}

run "dashboard_can_be_switched_off" {
  command = plan
  variables {
    name              = "aref-dev"
    dashboard_enabled = false
  }
  assert {
    condition     = length(aws_cloudwatch_dashboard.overview) == 0
    error_message = "dashboard_enabled = false creates none"
  }
}
