# Offline checks of capacity.tf, backup.tf and secrets.tf (ADR-0044): mock AWS, no account, no cost.

mock_provider "aws" {
  mock_resource "aws_bedrock_guardrail" {
    defaults = { guardrail_arn = "arn:aws:bedrock:ap-south-1:111122223333:guardrail/mockid", guardrail_id = "mockid" }
  }
  mock_resource "aws_bedrock_guardrail_version" {
    defaults = { version = "1" }
  }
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
  mock_resource "aws_sfn_state_machine" {
    defaults = { arn = "arn:aws:states:ap-south-1:111122223333:stateMachine:mock" }
  }
  mock_resource "aws_kms_key" {
    defaults = { arn = "arn:aws:kms:ap-south-1:111122223333:key/mock", key_id = "mock" }
  }
  mock_resource "aws_secretsmanager_secret" {
    defaults = { arn = "arn:aws:secretsmanager:ap-south-1:111122223333:secret:mock" }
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
  pipeline_image_tag = "abc1234-0123456789"
}

run "demo_size_is_the_default_and_adds_no_fixed_cost" {
  command = apply
  variables {
    name              = "aref-dev"
    service_image_tag = "abc1234-feedbeef00"
  }
  assert {
    condition     = length(aws_kms_key.app) == 0 && length(aws_secretsmanager_secret.sales_assistant) == 0
    error_message = "at demo size: no key of our own, and no secret until it is switched on"
  }
  assert {
    condition = (aws_lambda_function.agui[0].reserved_concurrent_executions == 5
      && aws_apigatewayv2_stage.default.default_route_settings[0].throttling_rate_limit == 2
    && length(aws_dynamodb_table.state[0].server_side_encryption) == 0)
    error_message = "at demo size the limits are today's"
  }
  assert {
    condition     = aws_dynamodb_table.checkpoints[0].ttl[0].attribute_name == "ttl" && aws_dynamodb_table.checkpoints[0].ttl[0].enabled
    error_message = "a paused report run is deleted by its ttl"
  }
}

run "one_dollar_cap_and_one_backup_for_chat_stream_and_reports" {
  command = apply
  variables {
    name              = "aref-dev"
    service_image_tag = "abc1234-feedbeef00"
    daily_usd_cap     = 0.2
  }
  assert {
    condition = alltrue([for f in [aws_lambda_function.service[0], aws_lambda_function.agui[0], aws_lambda_function.report[0]] :
      f.environment[0].variables["DAILY_USD_CAP"] == "0.2" && f.environment[0].variables["BUDGET_TABLE"] == "aref-dev-budget"
    && f.environment[0].variables["BACKUP_MODEL"] == "deepseek.v3.2"])
    error_message = "the three functions that write with the chat model share one counter, one cap and one backup"
  }
  assert {
    condition     = toset(keys(aws_cloudwatch_metric_alarm.counted)) == toset(["model-backups", "guardrail-skipped"])
    error_message = "a silent backup and a skipped guardrail each send a mail"
  }
}

run "no_backup" {
  command = apply
  variables {
    name         = "aref-dev"
    backup_model = ""
  }
  assert {
    condition     = !contains(keys(local.chat_env), "BACKUP_MODEL") && length(local.writer_model_arns) == 1
    error_message = "backup_model = \"\": today's behaviour and today's rights"
  }
}

run "the_secret_leaves_the_environment" {
  command = apply
  variables {
    name                    = "aref-dev"
    service_image_tag       = "abc1234-feedbeef00"
    secrets_manager_enabled = true
  }
  assert {
    condition = alltrue([for f in [aws_lambda_function.chat, aws_lambda_function.service[0], aws_lambda_function.agui[0]] :
      !contains(keys(f.environment[0].variables), "DEMAND_CLIENT_SECRET")
    && f.environment[0].variables["DEMAND_CLIENT_SECRET_ID"] == aws_secretsmanager_secret.sales_assistant[0].arn])
    error_message = "the functions carry the secret's ARN, never the secret"
  }
  assert {
    condition = jsondecode(aws_iam_role_policy.chat_secret[0].policy).Statement == [
    { Sid = "ReadOneSecret", Effect = "Allow", Action = "secretsmanager:GetSecretValue", Resource = aws_secretsmanager_secret.sales_assistant[0].arn }]
    error_message = "the chat role may read this one secret and nothing else"
  }
}

run "full_size" {
  command = apply
  variables {
    name              = "aref-prod"
    service_image_uri = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-service@sha256:0000000000000000000000000000000000000000000000000000000000000000"
    capacity          = "full"
  }
  assert {
    condition = (aws_lambda_function.agui[0].reserved_concurrent_executions == 400
      && aws_apigatewayv2_stage.default.default_route_settings[0].throttling_rate_limit == 100
      && aws_apigatewayv2_stage.default.default_route_settings[0].throttling_burst_limit == 200
    && local.chat_env["CHAT_TEAM_DAILY_CALLS"] == "1000000")
    error_message = "the numbers of ADR-0044"
  }
  assert {
    condition = (aws_kms_key.app[0].enable_key_rotation
      && alltrue([for t in [aws_dynamodb_table.state[0], aws_dynamodb_table.checkpoints[0], aws_dynamodb_table.budget] :
    t.server_side_encryption[0].kms_key_arn == aws_kms_key.app[0].arn]))
    error_message = "every table is encrypted with our own key, which AWS changes every year"
  }
}

run "capacity_is_demo_or_full" {
  command = plan
  variables {
    name     = "aref-dev"
    capacity = "huge"
  }
  expect_failures = [var.capacity]
}
