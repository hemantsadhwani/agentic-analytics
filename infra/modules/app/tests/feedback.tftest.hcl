# Offline checks of the nightly feedback file (feedback.tf, ADR-0056): mock AWS, no account, no cost.
#   terraform -chdir=infra/modules/app init -backend=false && terraform -chdir=infra/modules/app test
# What they prove: the export runs every night and may do two things only: read what everybody shares
# in the state table, and write files under feedback/.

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
  name                 = "aref-dev"
  permissions_boundary = "aref-workload-boundary"
  chat_lambda_zip      = "versions.tf" # any file: the module only hashes it
}

run "the_export_runs_nightly_with_two_rights" {
  command = apply
  assert {
    condition = (aws_scheduler_schedule.feedback_export[0].schedule_expression == "cron(20 0 * * ? *)"
      && aws_scheduler_schedule.feedback_export[0].schedule_expression_timezone == "UTC"
    && aws_lambda_function.feedback_export[0].handler == "agentic_reporting.core.feedback_export.handler")
    error_message = "every night at 00:20 UTC the schedule calls the export"
  }
  assert {
    condition = (
      jsonencode({ for s in jsondecode(aws_iam_role_policy.feedback_export[0].policy).Statement : s.Sid => s.Action }) == jsonencode({
        ReadTheSignals      = "dynamodb:Query"
        WriteTheNightlyFile = "s3:PutObject"
        Logs                = ["logs:CreateLogStream", "logs:PutLogEvents"]
      })
      && strcontains(aws_iam_role_policy.feedback_export[0].policy, "{\"ForAllValues:StringEquals\":{\"dynamodb:LeadingKeys\":[\"org\"]}}")
    && strcontains(aws_iam_role_policy.feedback_export[0].policy, "/feedback/*\""))
    error_message = "the export reads the shared part of the state table and writes under feedback/, nothing else"
  }
  assert {
    condition = (aws_iam_role.feedback_export[0].permissions_boundary == "arn:aws:iam::111122223333:policy/aref-workload-boundary"
    && aws_iam_role.feedback_schedule[0].permissions_boundary == "arn:aws:iam::111122223333:policy/aref-workload-boundary")
    error_message = "both roles wear the permissions boundary"
  }
  assert {
    condition = anytrue([for r in aws_s3_bucket_lifecycle_configuration.artifacts.rule :
    r.id == "expire-feedback" && r.filter[0].prefix == "feedback/" && r.expiration[0].days == 90])
    error_message = "a feedback file is deleted when the signals in the table are"
  }
  assert {
    condition = anytrue([for r in aws_s3_bucket_lifecycle_configuration.artifacts.rule :
    r.id == "expire-improvement" && r.filter[0].prefix == "improvement/" && r.expiration[0].days == 90])
    error_message = "what the improvement team made from those files is deleted as late"
  }
}

run "without_sign_in_there_is_no_state_table_and_no_export" {
  command = plan
  variables {
    auth_enabled = false
  }
  assert {
    condition     = length(aws_lambda_function.feedback_export) == 0 && length(aws_scheduler_schedule.feedback_export) == 0
    error_message = "no state table, so nothing to export"
  }
}
