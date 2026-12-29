# Offline checks of the improvement team's side on AWS (improvement.tf, ADR-0058): mock AWS, no account, no cost.
#   terraform -chdir=infra/modules/app init -backend=false && terraform -chdir=infra/modules/app test
# What they prove: off by default; on, one side reads the records and writes only below improvement/, and the
# other side reads the diagnoses only.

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
    condition = (length(aws_lambda_function.improve) == 0 && length(aws_sfn_state_machine.improve) == 0
      && length(aws_scheduler_schedule.improve) == 0 && length(aws_cloudwatch_log_group.improve) == 0
      && length(aws_iam_role.improve) == 0 && length(aws_iam_role.improve_sfn) == 0
      && length(aws_iam_role.improve_schedule) == 0 && length(aws_iam_role.improve_repair) == 0
      && length(aws_iam_role_policy.improve) == 0 && length(aws_iam_role_policy.improve_sfn) == 0
      && length(aws_iam_role_policy.improve_schedule) == 0 && length(aws_iam_role_policy.improve_repair) == 0
    && length(aws_cloudwatch_metric_alarm.improve) == 0)
    error_message = "switched off (the default), improvement.tf creates nothing"
  }
  assert {
    condition     = output.improvement_state_machine_arn == null && output.improvement_repair_role_arn == null
    error_message = "the outputs are null while off"
  }
}

run "it_needs_the_sign_in" {
  command = plan
  variables {
    improvement_enabled = true
    auth_enabled        = false
  }
  assert {
    condition     = length(aws_lambda_function.improve) == 0 && length(aws_iam_role.improve_repair) == 0
    error_message = "without sign-in there is no state table to read: nothing is created"
  }
}

run "no_repository_named_no_role_for_it" {
  command = apply
  variables { improvement_enabled = true }
  assert {
    condition     = length(aws_lambda_function.improve) == 1 && length(aws_iam_role.improve_repair) == 0 && length(aws_iam_role_policy.improve_repair) == 0
    error_message = "the role for GitHub exists only when a repository is named"
  }
}

run "on" {
  command = apply
  variables {
    improvement_enabled        = true
    improvement_github_subject = "repo:some-owner/some-repo"
    permissions_boundary       = "aref-workload-boundary"
  }
  assert {
    condition = (aws_lambda_function.improve[0].function_name == "aref-dev-improve" && aws_sfn_state_machine.improve[0].name == "aref-dev-improve"
      && aws_lambda_function.improve[0].handler == "agentic_reporting.agents.improvement.handler.handler"
      && aws_lambda_function.improve[0].filename == aws_lambda_function.chat.filename
    && jsondecode(aws_sfn_state_machine.improve[0].definition).States.Collect.TimeoutSeconds == aws_lambda_function.improve[0].timeout + 30)
    error_message = "the chat's own package with the team's handler, and a state machine that waits long enough"
  }
  assert {
    condition = alltrue([for role in [aws_iam_role.improve[0], aws_iam_role.improve_sfn[0], aws_iam_role.improve_schedule[0], aws_iam_role.improve_repair[0]] :
    role.permissions_boundary == "arn:aws:iam::111122223333:policy/aref-workload-boundary"])
    error_message = "all four roles wear the boundary"
  }
  assert {
    condition     = aws_scheduler_schedule.improve[0].schedule_expression == "cron(0 4 ? * MON *)" && aws_scheduler_schedule.improve[0].target[0].input == "{\"run\": \"weekly-<aws.scheduler.execution-id>\"}"
    error_message = "every Monday, each time with its own run id"
  }
  assert {
    condition     = length(aws_cloudwatch_metric_alarm.improve) == 2
    error_message = "one alarm on a failed run, one on a late run"
  }
}

run "the_aws_side_reads_records_and_writes_only_its_own_folder" {
  command = apply
  variables { improvement_enabled = true }
  assert {
    condition = toset(flatten([for s in jsondecode(aws_iam_role_policy.improve[0].policy).Statement : s.Action])) == toset([
      "bedrock:InvokeModel", "dynamodb:Query", "dynamodb:UpdateItem", "dynamodb:GetItem",
    "s3:GetObject", "s3:PutObject", "s3:ListBucket", "logs:CreateLogStream", "logs:PutLogEvents"])
    error_message = "the function may do these things and nothing else"
  }
  assert {
    condition = alltrue([for s in jsondecode(aws_iam_role_policy.improve[0].policy).Statement :
    s.Resource == ["arn:aws:s3:::mock/improvement/groups/*", "arn:aws:s3:::mock/improvement/diagnoses/*"] if contains(s.Action, "s3:PutObject")])
    error_message = "it writes groups and diagnoses, nothing else in the bucket"
  }
  assert {
    condition = alltrue([for s in jsondecode(aws_iam_role_policy.improve[0].policy).Statement :
    s.Condition["ForAllValues:StringLike"]["dynamodb:LeadingKeys"] == ["org", "org.*"] if contains(s.Action, "dynamodb:Query")])
    error_message = "it reads what everybody shares, never the rows of a person"
  }
  assert {
    condition     = [for s in jsondecode(aws_iam_role_policy.improve[0].policy).Statement : s.Sid if contains(s.Resource, "*")] == []
    error_message = "every right names its resource"
  }
  assert {
    condition = (jsondecode(aws_iam_role_policy.improve_sfn[0].policy).Statement[0].Resource == [aws_lambda_function.improve[0].arn]
    && jsondecode(aws_iam_role_policy.improve_schedule[0].policy).Statement[0].Resource == [aws_sfn_state_machine.improve[0].arn])
    error_message = "the schedule starts this state machine, and that calls this function"
  }
}

run "the_repository_side_reads_diagnoses_only" {
  command = apply
  variables {
    improvement_enabled        = true
    improvement_github_subject = "repo:some-owner@1/some-repo@2"
  }
  assert {
    condition = jsondecode(aws_iam_role.improve_repair[0].assume_role_policy).Statement[0].Condition == { StringEquals = {
      "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
    "token.actions.githubusercontent.com:sub" = "repo:some-owner@1/some-repo@2:ref:refs/heads/main" } }
    error_message = "this repository's main branch only, by an exact match"
  }
  assert {
    condition = toset(flatten([for s in jsondecode(aws_iam_role_policy.improve_repair[0].policy).Statement : s.Action])) == toset([
    "s3:GetObject", "s3:ListBucket", "bedrock:InvokeModel"])
    error_message = "it reads and calls models; it writes nothing on AWS"
  }
  assert {
    condition = alltrue([for s in jsondecode(aws_iam_role_policy.improve_repair[0].policy).Statement :
    s.Resource == ["arn:aws:s3:::mock/improvement/diagnoses/*"] if contains(s.Action, "s3:GetObject")])
    error_message = "no feedback file and no group: the diagnoses only"
  }
  assert {
    condition = alltrue([for s in jsondecode(aws_iam_role_policy.improve_repair[0].policy).Statement :
    s.Condition.StringLike["s3:prefix"] == ["improvement/diagnoses/*"] if contains(s.Action, "s3:ListBucket")])
    error_message = "it cannot list anything else in the bucket"
  }
}

run "a_wide_subject_is_refused" {
  command = plan
  variables {
    improvement_enabled        = true
    improvement_github_subject = "repo:some-owner/*"
  }
  expect_failures = [var.improvement_github_subject]
}
