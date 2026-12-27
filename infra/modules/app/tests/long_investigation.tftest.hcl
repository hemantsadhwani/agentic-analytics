# Offline checks of long investigations (long_investigation.tf, ADR-0049): mock AWS, no account, no cost.
#   terraform -chdir=infra/modules/app init -backend=false && terraform -chdir=infra/modules/app test
# What they prove: off by default (nothing created and no environment changed; only the rule that deletes
# old files is there); on, the function, the state machine, the routes and every grant are the design's and no wider.

mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
  mock_resource "aws_iam_role" {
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
    defaults = { id = "ap-south-1_mock", arn = "arn:aws:cognito-idp:ap-south-1:111122223333:userpool/ap-south-1_mock", endpoint = "cognito-idp.ap-south-1.amazonaws.com/ap-south-1_mock" }
  }
  mock_resource "aws_sfn_state_machine" {
    defaults = { arn = "arn:aws:states:ap-south-1:111122223333:stateMachine:mock" }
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
  chat_lambda_zip = "../../site/index.html" # any file: the module only hashes it
  name            = "aref-dev"
}

run "off_by_default_creates_nothing" {
  command = plan
  assert {
    condition = (length(aws_lambda_function.long) == 0 && length(aws_sfn_state_machine.long) == 0
      && length(aws_iam_role.long) == 0 && length(aws_iam_role.long_sfn) == 0
      && length(aws_iam_role_policy.long) == 0 && length(aws_iam_role_policy.long_sfn) == 0
      && length(aws_iam_role_policy.long_shared) == 0 && length(aws_iam_role_policy.chat_long) == 0
      && length(aws_apigatewayv2_route.long) == 0 && length(aws_cloudwatch_log_group.long) == 0
    && length(aws_cloudwatch_metric_alarm.long_failed) == 0)
    error_message = "switched off (the default), long_investigation.tf creates nothing"
  }
  assert {
    condition = (length(aws_s3_bucket_lifecycle_configuration.artifacts.rule) == 2
      && aws_s3_bucket_lifecycle_configuration.artifacts.rule[1].filter[0].prefix == "reports/long/"
    && aws_s3_bucket_lifecycle_configuration.artifacts.rule[1].expiration[0].days == 90)
    error_message = "off too, files from when it was on are deleted after 90 days"
  }
  assert {
    condition     = output.long_state_machine_arn == null && output.long_function == null
    error_message = "the outputs are null while off"
  }
}

run "off_changes_no_environment_and_no_page_setting" {
  command = apply
  assert {
    condition = length([for name in keys(aws_lambda_function.chat.environment[0].variables) : name
    if startswith(name, "LONG_") || contains(["AUTH_USER_POOL_ID", "SALES_DATA_READERS"], name)]) == 0
    error_message = "off, the chat functions' environment holds nothing of this feature"
  }
  assert {
    condition     = !can(jsondecode(aws_s3_object.site_config.content).long_investigations)
    error_message = "off, config.json is as before: the page shows nothing"
  }
}

run "it_needs_the_sign_in" {
  command = plan
  variables {
    long_investigations_enabled = true
    auth_enabled                = false
    service_image_uri           = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-service@sha256:1111111111111111111111111111111111111111111111111111111111111111"
  }
  assert {
    condition     = length(aws_lambda_function.long) == 0 && length(aws_sfn_state_machine.long) == 0
    error_message = "without sign-in nobody can own a job: nothing is created"
  }
}

run "it_needs_the_service_image" {
  command = apply
  variables { long_investigations_enabled = true }
  assert {
    condition = (length(aws_lambda_function.long) == 0 && length(aws_sfn_state_machine.long) == 0
    && length(aws_apigatewayv2_route.long) == 0 && !can(jsondecode(aws_s3_object.site_config.content).long_investigations))
    error_message = "the zip chat function has no such routes: nothing is created and the page shows nothing"
  }
}

run "on" {
  command = apply
  variables {
    service_image_uri           = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-service@sha256:1111111111111111111111111111111111111111111111111111111111111111"
    long_investigations_enabled = true
    permissions_boundary        = "aref-workload-boundary"
    sales_data_readers          = ["sales", "board"]
    long_wait_days              = 3
  }
  assert {
    condition = (aws_lambda_function.long[0].function_name == "aref-dev-long" && aws_sfn_state_machine.long[0].name == "aref-dev-long"
      && aws_lambda_function.long[0].handler == "agentic_reporting.long_investigation.handler.handler"
      && aws_lambda_function.long[0].filename == aws_lambda_function.chat.filename
      && aws_lambda_function.long[0].timeout == 300
    && aws_sfn_state_machine.long[0].type == "STANDARD")
    error_message = "the chat's own package with the step handler, and a Standard state machine"
  }
  assert {
    condition = (aws_iam_role.long[0].permissions_boundary == "arn:aws:iam::111122223333:policy/aref-workload-boundary"
    && aws_iam_role.long_sfn[0].permissions_boundary == "arn:aws:iam::111122223333:policy/aref-workload-boundary")
    error_message = "both roles wear the boundary"
  }
  assert {
    condition = (jsondecode(aws_sfn_state_machine.long[0].definition).TimeoutSeconds == 3 * 86400 + 8 * 3600
      && jsondecode(aws_sfn_state_machine.long[0].definition).States.AskApproval.TimeoutSeconds == 3 * 86400
      && jsondecode(aws_sfn_state_machine.long[0].definition).States.Test.MaxConcurrency == 4
      && jsondecode(aws_sfn_state_machine.long[0].definition).States.Start.TimeoutSeconds == 330
    && jsondecode(aws_sfn_state_machine.long[0].definition).States.Start.Parameters.FunctionName == aws_lambda_function.long[0].arn)
    error_message = "the definition file is filled with this environment's numbers; the wait has an end"
  }
  assert {
    condition = (aws_lambda_function.chat.environment[0].variables["LONG_INVESTIGATIONS"] == "1"
      && aws_lambda_function.chat.environment[0].variables["LONG_STATE_MACHINE_ARN"] == aws_sfn_state_machine.long[0].arn
      && alltrue([for name in ["LONG_INVESTIGATIONS", "LONG_WAIT_DAYS", "AUTH_USER_POOL_ID", "SALES_DATA_READERS", "STATE_TABLE", "BLOB_STORE", "BUDGET_TABLE", "DOC_INDEX_BUCKET", "EMBEDDER"] :
    aws_lambda_function.chat.environment[0].variables[name] == aws_lambda_function.long[0].environment[0].variables[name]]))
    error_message = "the API and the steps read the same store, files, books, index, pool and readers"
  }
  assert {
    condition = (aws_lambda_function.long[0].environment[0].variables["SALES_DATA_READERS"] == "sales,board"
      && aws_lambda_function.long[0].environment[0].variables["LONG_WAIT_DAYS"] == "3"
    && !contains(keys(aws_lambda_function.long[0].environment[0].variables), "FORECAST_MCP_URL"))
    error_message = "the readers and the wait reach the steps; a step reads the forecast file itself"
  }
  assert {
    condition     = jsondecode(aws_s3_object.site_config.content).long_investigations == true
    error_message = "on, the page is told"
  }
  assert {
    condition     = length(aws_s3_bucket_lifecycle_configuration.artifacts.rule) == 2 && aws_s3_bucket_lifecycle_configuration.artifacts.rule[1].filter[0].prefix == "reports/long/"
    error_message = "large results go after 90 days, and only they"
  }
}

run "the_routes_need_a_token" {
  command = apply
  variables {
    long_investigations_enabled = true
    service_image_uri           = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-service@sha256:1111111111111111111111111111111111111111111111111111111111111111"
  }
  assert {
    condition     = length(aws_apigatewayv2_route.long) == 8 && alltrue([for route in aws_apigatewayv2_route.long : route.authorization_type == "JWT"])
    error_message = "eight routes, each behind the JWT authorizer"
  }
}

run "the_grants_are_no_wider" {
  command = apply
  variables {
    long_investigations_enabled = true
    service_image_uri           = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-service@sha256:1111111111111111111111111111111111111111111111111111111111111111"
  }
  assert {
    condition = toset(flatten([for s in jsondecode(aws_iam_role_policy.long[0].policy).Statement : s.Action])) == toset([
      "bedrock:InvokeModel", "dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Query",
      "dynamodb:DeleteItem", "s3:GetObject", "s3:PutObject", "s3:ListBucket", "s3vectors:QueryVectors",
      "s3vectors:GetVectors", "s3vectors:ListVectors", "s3vectors:GetIndex", "s3vectors:PutVectors", "s3vectors:DeleteVectors",
      "cognito-idp:AdminGetUser", "cognito-idp:AdminListGroupsForUser", "states:SendTaskSuccess",
    "logs:CreateLogStream", "logs:PutLogEvents"])
    error_message = "the steps may do these things and nothing else"
  }
  assert {
    condition     = [for s in jsondecode(aws_iam_role_policy.long[0].policy).Statement : s.Sid if contains(s.Resource, "*")] == ["AnswerATaskToken"]
    error_message = "only the task token has no resource to name"
  }
  assert {
    condition = alltrue([for s in concat(jsondecode(aws_iam_role_policy.long[0].policy).Statement, jsondecode(aws_iam_role_policy.chat_long[0].policy).Statement) :
      s.Resource == ["arn:aws:s3vectors:ap-south-1:111122223333:bucket/aref-dev-vectors-111122223333/index/cases-*"]
    if contains(s.Action, "s3vectors:PutVectors") || contains(s.Action, "s3vectors:DeleteVectors")])
    error_message = "rows are written and deleted in the cases' index only, never in the documents'"
  }
  assert {
    condition = toset(flatten([for s in jsondecode(aws_iam_role_policy.chat_long[0].policy).Statement : s.Action])) == toset([
      "states:StartExecution", "states:SendTaskSuccess", "cognito-idp:AdminGetUser",
    "cognito-idp:AdminListGroupsForUser", "s3vectors:PutVectors", "s3vectors:DeleteVectors"])
    error_message = "the chat gains these six actions and no other"
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.long_sfn[0].policy).Statement[0].Resource == [aws_lambda_function.long[0].arn]
    error_message = "the state machine calls its one function"
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.long_failed[0].alarm_actions == toset([aws_sns_topic.alarms.arn]) && length(aws_cloudwatch_metric_alarm.long_failed[0].metric_query) == 4
    error_message = "one alarm on failed, late and aborted jobs, on the module's topic"
  }
}

run "bad_numbers_are_refused" {
  command = plan
  variables {
    long_investigations_enabled = true
    long_wait_days              = 0
    long_parallel               = 5
    sales_data_readers          = []
  }
  expect_failures = [var.long_wait_days, var.long_parallel, var.sales_data_readers]
}
