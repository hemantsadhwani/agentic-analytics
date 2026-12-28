# Offline checks of the learning loop (learning.tf, ADR-0046): mock AWS, no account, no cost.
#   terraform -chdir=infra/modules/app init -backend=false && terraform -chdir=infra/modules/app test
# What they prove: off by default (nothing created, no new setting in the app); on, five steps in
# order, one release at most, and every grant is the design's and no wider.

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
  chat_lambda_zip    = "../../site/index.html" # any file: the module only hashes it
  pipeline_image_tag = "abc1234-0123456789"
}

run "learning_off_by_default_changes_nothing" {
  command = plan
  variables {
    name = "aref-dev"
  }
  assert {
    condition = (length(aws_lambda_function.learning) == 0 && length(aws_cloudwatch_log_group.learning) == 0
      && length(aws_sfn_state_machine.learning) == 0 && length(aws_scheduler_schedule.learning) == 0
      && length(aws_iam_role.learning) == 0 && length(aws_iam_role.learning_sfn) == 0 && length(aws_iam_role.learning_schedule) == 0
      && length(aws_iam_role_policy.learning) == 0 && length(aws_iam_role_policy.learning_sfn) == 0
      && length(aws_iam_role_policy.learning_schedule) == 0 && length(aws_iam_role_policy.learning_pull_shared) == 0
      && length(aws_iam_role_policy.chat_learning) == 0 && length(aws_secretsmanager_secret_version.learning_person_key) == 0
      && length(aws_secretsmanager_secret.learning_person_key) == 0
    && length(aws_cloudwatch_metric_alarm.learning_failed) == 0)
    error_message = "switched off (the default), learning.tf creates nothing: merging it changes no plan"
  }
  assert {
    condition     = length(local.chat_learning_env) == 0
    error_message = "off, the app gets no new setting"
  }
  assert {
    # The second rule belongs to the long investigations and is always there (ADR-0049).
    condition     = join(",", [for r in aws_s3_bucket_lifecycle_configuration.artifacts.rule : r.id]) == "expire-old-versions,expire-long-investigations"
    error_message = "off, the learning loop adds no rule to the bucket"
  }
}

run "learning_needs_sign_in_and_the_image" {
  command = plan
  variables {
    name               = "aref-dev"
    learning_enabled   = true
    pipeline_image_tag = ""
  }
  assert {
    condition     = length(aws_lambda_function.learning) == 0 && length(aws_sfn_state_machine.learning) == 0
    error_message = "without the pipeline image there is nothing to run"
  }
}

run "learning_on" {
  command = apply
  variables {
    name             = "aref-dev"
    learning_enabled = true
    auth_enabled     = true
  }
  assert {
    condition = (aws_lambda_function.learning[0].image_config[0].command[0] == "agentic_reporting.learning.handler.handler"
      && aws_lambda_function.learning[0].image_uri == aws_lambda_function.pipeline[0].image_uri
    && aws_lambda_function.learning[0].environment[0].variables["LLM_MODEL"] == var.chat_model)
    error_message = "the job runs the pipeline's image, and its test asks the model the people get"
  }
  assert {
    condition = (jsondecode(aws_sfn_state_machine.learning[0].definition).StartAt == "Group"
      && [for s in ["Group", "Propose", "Route", "Test", "Release"] : jsondecode(aws_sfn_state_machine.learning[0].definition).States[s].Next]
    == ["Propose", "Route", "Test", "Release", "Done"])
    error_message = "group, propose, route, test, release: in this order"
  }
  assert {
    condition = alltrue([for s in ["Group", "Propose", "Route", "Test", "Release"] :
      jsondecode(aws_sfn_state_machine.learning[0].definition).States[s].Parameters.Payload["run.$"] == "$$.Execution.Name"
      && jsondecode(aws_sfn_state_machine.learning[0].definition).States[s].Catch[0].Next == "SomebodyElseReleased"
    && contains(jsondecode(aws_sfn_state_machine.learning[0].definition).States[s].Retry[0].ErrorEquals, "Superseded")])
    error_message = "a retried step belongs to the same run, and a lost race is not an error"
  }
  assert {
    condition = one([for s in jsondecode(aws_iam_role_policy.learning[0].policy).Statement : length(s.Resource)
    if s.Sid == "DraftAndTestModels"]) == 2
    error_message = "the job may ask two models: the one that drafts and the one people get"
  }
  assert {
    condition     = aws_scheduler_schedule.learning[0].schedule_expression == "cron(0 3 1 * ? *)"
    error_message = "the job runs once a month unless the setting says otherwise"
  }
  assert {
    condition = (alltrue([for s in jsondecode(aws_iam_role_policy.learning[0].policy).Statement :
      !contains(s.Action, "*") && !contains(s.Resource, "*") && !contains(s.Action, "s3:DeleteObject")])
      && one([for s in jsondecode(aws_iam_role_policy.learning[0].policy).Statement : s.Action
    if s.Sid == "ReadTheRecordsPeopleMade"]) == ["dynamodb:Query"])
    error_message = "the job reads the records and changes none of them, deletes nothing, and has no wildcard grant"
  }
  assert {
    condition = [for s in jsondecode(aws_iam_role_policy.learning[0].policy).Statement : [s.Action, s.Resource]
      if s.Effect == "Deny"] == [[["s3:PutObject"],
    ["${aws_s3_bucket.artifacts.arn}/learning/yeses.json"]]]
    error_message = "the job can never write the file with the yeses: only a person says yes"
  }
  assert {
    condition = alltrue([for s in jsondecode(aws_iam_role_policy.chat_learning[0].policy).Statement :
    s.Action == ["s3:GetObject"] || s.Action == ["secretsmanager:GetSecretValue"]])
    error_message = "the app reads the learned names and can never write them"
  }
  assert {
    condition = (!var.secrets_manager_enabled && contains(keys(local.chat_learning_env), "LEARNING_PERSON_KEY_ID")
    && !contains(keys(local.chat_learning_env), "LEARNING_PERSON_KEY"))
    error_message = "the key is always in Secrets Manager: the app's settings hold its name, not the key"
  }
  assert {
    condition = (aws_secretsmanager_secret_version.learning_person_key[0].secret_string_wo_version == 1
    && nonsensitive(aws_secretsmanager_secret_version.learning_person_key[0].secret_string_wo) == null)
    error_message = "the key is handed over write-only: it is in no state and no plan"
  }
  assert {
    condition = one([for s in jsondecode(aws_iam_role_policy.learning[0].policy).Statement : s.Condition["ForAllValues:StringEquals"]["dynamodb:LeadingKeys"]
    if s.Sid == "ReadTheRecordsPeopleMade"]) == ["org"]
    error_message = "the job reads the shared part of the table only, never a person's own part"
  }
  assert {
    condition = one([for r in aws_s3_bucket_lifecycle_configuration.artifacts.rule : r.expiration[0].days
    if length(r.expiration) > 0 && r.filter[0].prefix == "learning/runs/"]) == 90
    error_message = "a run's working files are deleted after 90 days, like the records they came from"
  }
  assert {
    condition = (toset(flatten([for q in aws_cloudwatch_metric_alarm.learning_failed[0].metric_query : [for m in q.metric : m.metric_name]]))
    == toset(["ExecutionsFailed", "ExecutionsTimedOut", "ExecutionsAborted"]))
    error_message = "a run that ran out of time or was stopped rings the alarm too"
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.learning_schedule[0].policy).Statement[0].Action == ["states:StartExecution"]
    error_message = "the schedule may start this state machine and nothing else"
  }
}

run "paused_stops_everything_and_deletes_nothing" {
  command = plan
  variables {
    name             = "aref-dev"
    learning_enabled = true
    learning_paused  = true
    auth_enabled     = true
  }
  assert {
    condition = (nonsensitive(local.chat_learning_env["LEARNING_ENABLED"]) == "paused" && aws_scheduler_schedule.learning[0].state == "DISABLED"
    && length(aws_lambda_function.learning) == 1 && length(aws_secretsmanager_secret.learning_person_key) == 1)
    error_message = "paused: the app only forgets, the schedule is off, and every resource stays"
  }
}

run "prod_runs_devs_image" {
  command = plan
  variables {
    name               = "aref-prod"
    learning_enabled   = true
    auth_enabled       = true
    pipeline_image_tag = ""
    pipeline_image_uri = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-pipeline@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  }
  assert {
    condition     = length(aws_iam_role_policy.learning_pull_shared) == 1
    error_message = "prod may pull the image dev built"
  }
}

run "a_model_outside_the_region_is_refused" {
  command = plan
  variables {
    name                 = "aref-dev"
    learning_draft_model = "apac.amazon.nova-lite-v1:0"
  }
  expect_failures = [var.learning_draft_model]
}
