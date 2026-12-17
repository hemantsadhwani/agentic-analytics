# Offline checks of guardrail.tf (ADR-0034): mock AWS, no account, no cost.
# Off by default it creates nothing and adds nothing to the chat; on, one tagged guardrail, one
# published version, its id in the chat environment and ApplyGuardrail on that guardrail only.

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

run "guardrail_off_by_default_creates_nothing" {
  command = plan
  variables {
    name = "aref-dev"
  }
  assert {
    condition     = length(aws_bedrock_guardrail.chat) == 0 && length(aws_bedrock_guardrail_version.chat) == 0
    error_message = "switched off (the default), guardrail.tf creates nothing: merging it changes no plan"
  }
  assert {
    condition     = !contains(keys(local.chat_env), "AR_GUARDRAIL_ID") && output.guardrail_id == ""
    error_message = "with the guardrail off the chat gets no guardrail id"
  }
}

run "guardrail_on_dev" {
  command = apply
  variables {
    name              = "aref-dev"
    guardrail_enabled = true
  }
  assert {
    condition     = aws_bedrock_guardrail.chat[0].name == "aref-dev-guardrail"
    error_message = "one guardrail, named for the environment"
  }
  assert {
    condition = (local.chat_env["AR_GUARDRAIL_ID"] == aws_bedrock_guardrail.chat[0].guardrail_id
    && local.chat_env["AR_GUARDRAIL_VERSION"] == aws_bedrock_guardrail_version.chat[0].version)
    error_message = "the chat applies the published version, never DRAFT"
  }
}
