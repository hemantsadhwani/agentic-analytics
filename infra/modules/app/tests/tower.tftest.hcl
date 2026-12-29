# Offline checks of the Sales Control Tower (tower.tf, ADR-0053): mock AWS, no account, no cost.
#   terraform -chdir=infra/modules/app init -backend=false && terraform -chdir=infra/modules/app test
# What they prove: off by default; off, only the routes exist; new sales data starts one look; the service
# may start this one state machine and nothing else; no role is wider than its work.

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
  chat_lambda_zip = "versions.tf" # any file: the module only hashes it
  name            = "aref-dev"
}

run "off_by_default_creates_nothing" {
  command = plan
  assert {
    condition = (length(aws_lambda_function.tower) == 0 && length(aws_sfn_state_machine.tower) == 0
      && length(aws_iam_role.tower) == 0 && length(aws_iam_role.tower_sfn) == 0 && length(aws_iam_role.tower_events) == 0
      && length(aws_iam_role_policy.chat_tower) == 0 && length(aws_iam_role_policy.tower_secret) == 0
      && length(aws_cloudwatch_event_rule.tower) == 0 && length(aws_cloudwatch_metric_alarm.tower_failed) == 0
    && length(aws_apigatewayv2_route.tower) == 0)
    error_message = "switched off (the default) and without the service image, tower.tf creates nothing"
  }
  assert {
    condition     = output.tower_state_machine_arn == null && output.tower_function == null
    error_message = "the outputs are null while off"
  }
}

run "off_the_routes_still_answer" {
  command = apply
  variables {
    service_image_uri = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-service@sha256:1111111111111111111111111111111111111111111111111111111111111111"
  }
  assert {
    condition     = length(aws_apigatewayv2_route.tower) == 14 && alltrue([for route in aws_apigatewayv2_route.tower : route.authorization_type == "NONE"])
    error_message = "fourteen routes without a JWT authorizer: the service checks the token, and says that the tower is off"
  }
  assert {
    condition = (length(aws_lambda_function.tower) == 0 && length(aws_iam_role_policy.chat_tower) == 0
    && !contains(keys(aws_lambda_function.chat.environment[0].variables), "TOWER_STATE_MACHINE_ARN"))
    error_message = "off, the service may start nothing and knows of no state machine"
  }
}

run "it_needs_the_service_image" {
  command = plan
  variables { control_tower_enabled = true }
  assert {
    condition     = length(aws_lambda_function.tower) == 0 && length(aws_sfn_state_machine.tower) == 0 && length(aws_apigatewayv2_route.tower) == 0
    error_message = "the zip chat function has no such routes: nothing is created"
  }
}

run "on" {
  command = apply
  variables {
    service_image_uri     = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-service@sha256:1111111111111111111111111111111111111111111111111111111111111111"
    control_tower_enabled = true
    permissions_boundary  = "aref-workload-boundary"
  }
  assert {
    condition = (aws_lambda_function.tower[0].function_name == "aref-dev-tower" && aws_sfn_state_machine.tower[0].name == "aref-dev-tower"
      && aws_lambda_function.tower[0].handler == "agentic_reporting.workflows.tower.handler.handler"
      && aws_lambda_function.tower[0].filename == aws_lambda_function.chat.filename
      && aws_lambda_function.tower[0].timeout == 300
    && aws_sfn_state_machine.tower[0].type == "STANDARD")
    error_message = "the chat's own package with the tower's handler, and a Standard state machine"
  }
  assert {
    condition = alltrue([for role in [aws_iam_role.tower[0], aws_iam_role.tower_sfn[0]] :
    role.permissions_boundary == "arn:aws:iam::111122223333:policy/aref-workload-boundary"])
    error_message = "both roles wear the boundary"
  }
  assert {
    condition = (jsondecode(aws_sfn_state_machine.tower[0].definition).TimeoutSeconds == 2 * 3600
      && jsondecode(aws_sfn_state_machine.tower[0].definition).States.Investigate.TimeoutSeconds == 330
      && length(jsondecode(aws_sfn_state_machine.tower[0].definition).States.Investigate.Retry) == 3
      && jsondecode(aws_sfn_state_machine.tower[0].definition).States.Investigate.Retry[0].MaxAttempts == 0
    && jsondecode(aws_sfn_state_machine.tower[0].definition).States.Open.Parameters.FunctionName == aws_lambda_function.tower[0].arn)
    error_message = "the definition file is filled with this environment's numbers"
  }
  assert {
    condition = (output.tower_state_machine_arn == "arn:aws:states:ap-south-1:111122223333:stateMachine:aref-dev-tower"
      && aws_lambda_function.chat.environment[0].variables["TOWER_STATE_MACHINE_ARN"] == output.tower_state_machine_arn
    && aws_lambda_function.tower[0].environment[0].variables["TOWER_STATE_MACHINE_ARN"] == output.tower_state_machine_arn)
    error_message = "the service and the function name the machine that was made"
  }
  assert {
    condition = alltrue([for name in ["STATE_TABLE", "BLOB_STORE", "BUDGET_TABLE", "DOC_INDEX_BUCKET", "EMBEDDER", "FORECAST_KEY", "DAILY_USD_CAP", "DEMAND_ENABLED"] :
    aws_lambda_function.chat.environment[0].variables[name] == aws_lambda_function.tower[0].environment[0].variables[name]])
    error_message = "the page and the steps read the same store, books, index and forecasts"
  }
  assert {
    condition     = !contains(keys(aws_lambda_function.tower[0].environment[0].variables), "FORECAST_MCP_URL")
    error_message = "the watcher reads the forecast file itself"
  }
  assert {
    condition     = length(aws_cloudwatch_event_rule.tower) == 0
    error_message = "without the sales pipeline there is nothing to listen to"
  }
}

run "new_sales_data_starts_a_look" {
  command = apply
  variables {
    service_image_uri      = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-service@sha256:1111111111111111111111111111111111111111111111111111111111111111"
    pipeline_image_tag     = "abc1234-feedbeef00"
    sales_pipeline_enabled = true
    control_tower_enabled  = true
  }
  assert {
    condition = jsondecode(aws_cloudwatch_event_rule.tower[0].event_pattern) == {
      source        = ["aws.states"]
      "detail-type" = ["Step Functions Execution Status Change"]
      detail        = { status = ["SUCCEEDED"], stateMachineArn = [aws_sfn_state_machine.sales[0].arn] }
    }
    error_message = "only a run of the sales pipeline that succeeded starts a look"
  }
  assert {
    condition     = jsondecode(aws_cloudwatch_event_target.tower[0].input) == { go = "watch", month = "", run = "", owner = "org" }
    error_message = "it starts a live look at the newest closed month"
  }
}

run "the_grants_are_no_wider" {
  command = apply
  variables {
    service_image_uri      = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-service@sha256:1111111111111111111111111111111111111111111111111111111111111111"
    pipeline_image_tag     = "abc1234-feedbeef00"
    sales_pipeline_enabled = true
    control_tower_enabled  = true
  }
  assert {
    condition = toset(flatten([for s in jsondecode(aws_iam_role_policy.tower[0].policy).Statement : s.Action])) == toset([
      "bedrock:InvokeModel", "dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Query",
      "s3:GetObject", "s3:PutObject", "s3:ListBucket", "s3vectors:QueryVectors", "s3vectors:GetVectors",
    "s3vectors:ListVectors", "s3vectors:GetIndex", "states:StartExecution", "logs:CreateLogStream", "logs:PutLogEvents"])
    error_message = "the steps may do these things and nothing else"
  }
  assert {
    condition     = [for s in jsondecode(aws_iam_role_policy.tower[0].policy).Statement : s.Sid if contains(s.Resource, "*")] == []
    error_message = "every right names its resource"
  }
  assert {
    condition     = [for s in jsondecode(aws_iam_role_policy.tower[0].policy).Statement : s.Resource if s.Sid == "LargeResults"] == [["arn:aws:s3:::mock/reports/long/C-*"]]
    error_message = "the tower reads and writes the files of its own cases only"
  }
  assert {
    condition = alltrue([for policy in [aws_iam_role_policy.chat_tower[0].policy, aws_iam_role_policy.tower_events[0].policy] :
      jsondecode(policy).Statement == [{ Sid = "StartTheTowersRuns", Effect = "Allow", Action = ["states:StartExecution"],
    Resource = ["arn:aws:states:ap-south-1:111122223333:stateMachine:aref-dev-tower"] }]])
    error_message = "the service and the rule may start runs of this one state machine, and nothing else"
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.tower_sfn[0].policy).Statement[0].Resource == [aws_lambda_function.tower[0].arn]
    error_message = "the state machine calls its one function"
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.tower_failed[0].alarm_actions == toset([aws_sns_topic.alarms.arn]) && length(aws_cloudwatch_metric_alarm.tower_failed[0].metric_query) == 4
    error_message = "one alarm on failed, late and aborted runs, on the module's topic"
  }
}
