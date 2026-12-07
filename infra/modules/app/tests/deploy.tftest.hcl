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
  chat_lambda_zip    = "../../site/index.html" # any file: the module only hashes it
  site_dir           = "../../site"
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
