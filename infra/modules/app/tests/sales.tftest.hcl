# Offline checks of the sales data pipeline (sales.tf, ADR-0047): mock AWS, no account, no cost.
#   terraform -chdir=infra/modules/app init -backend=false && terraform -chdir=infra/modules/app test
# What they prove: off by default nothing exists; on, the tables are the contract's, the run stops
# where the design says, and every grant is only what the pipeline needs.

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

run "sales_off_by_default_creates_nothing" {
  command = plan
  variables {
    name = "aref-dev"
  }
  assert {
    condition = (length(aws_s3_bucket.sales) == 0 && length(aws_glue_catalog_database.sales) == 0
      && length(aws_glue_catalog_table.sales) == 0 && length(aws_glue_catalog_table.sales_ops) == 0
      && length(aws_athena_workgroup.sales) == 0 && length(aws_lambda_function.sales) == 0
      && length(aws_cloudwatch_log_group.sales) == 0 && length(aws_sfn_state_machine.sales) == 0
      && length(aws_scheduler_schedule.sales) == 0 && length(aws_cloudwatch_metric_alarm.sales) == 0
      && length(aws_iam_role.sales) == 0 && length(aws_iam_role.sales_sfn) == 0 && length(aws_iam_role.sales_schedule) == 0
      && length(aws_s3_bucket_policy.sales) == 0 && length(aws_s3_bucket_versioning.sales) == 0
    && output.sales_bucket == null && output.sales_state_machine_arn == null && output.sales_databases == null)
    error_message = "switched off (the default), sales.tf creates nothing: merging it changes no plan"
  }
}

run "sales_needs_the_pipeline_image" {
  command = plan
  variables {
    name                   = "aref-dev"
    sales_pipeline_enabled = true
    pipeline_image_tag     = ""
  }
  assert {
    condition     = length(aws_lambda_function.sales) == 0 && length(aws_s3_bucket.sales) == 0 && length(aws_glue_catalog_table.sales) == 0
    error_message = "no pipeline image: no sales resource, even with the switch on"
  }
}

run "sales_on_dev" {
  command = apply
  variables {
    name                   = "aref-dev"
    sales_pipeline_enabled = true
    permissions_boundary   = "aref-workload-boundary"
  }
  assert {
    condition = (aws_s3_bucket.sales[0].bucket == "aref-dev-sales-111122223333"
      && aws_lambda_function.sales[0].function_name == "aref-dev-sales"
      && aws_sfn_state_machine.sales[0].name == "aref-dev-sales"
      && aws_athena_workgroup.sales[0].name == "aref-dev-sales"
    && output.sales_databases == { gold = "aref_dev_sales_gold", silver = "aref_dev_sales_silver", ops = "aref_dev_sales_ops" })
    error_message = "the names in docs/data/sales_tables.md"
  }
  assert {
    condition = (length([for k, t in aws_glue_catalog_table.sales : k if startswith(k, "gold/")]) == 14
      && length([for k, t in aws_glue_catalog_table.sales : k if startswith(k, "silver/")]) == 15
    && toset(keys(aws_glue_catalog_table.sales_ops)) == toset(["run_balance", "raw_files"]))
    error_message = "14 gold tables, 15 silver tables (quarantine and repeats among them), 2 ops tables"
  }
  assert {
    condition = (aws_glue_catalog_table.sales["gold/fact_sales"].database_name == "aref_dev_sales_gold"
      && [for c in aws_glue_catalog_table.sales["gold/fact_sales"].storage_descriptor[0].columns : c.type if c.name == "sales_amount"] == ["decimal(19,4)"]
      && [for c in aws_glue_catalog_table.sales["gold/fact_sales"].storage_descriptor[0].columns : c.name][19] == "raw_file"
      && [for c in aws_glue_catalog_table.sales["gold/fact_sales"].storage_descriptor[0].columns : c.name][20] == "raw_row"
      && length(aws_glue_catalog_table.sales["gold/monthly_sales"].storage_descriptor[0].columns) == 9
    && aws_glue_catalog_table.sales["gold/fact_sales"].storage_descriptor[0].location == "s3://aref-dev-sales-111122223333/live/gold/fact_sales/")
    error_message = "the contract's columns, exact money, lineage last, and a fixed address"
  }
  assert {
    condition = (one(aws_athena_workgroup.sales[0].configuration).bytes_scanned_cutoff_per_query == 104857600
      && one(aws_athena_workgroup.sales[0].configuration).enforce_workgroup_configuration
    && one(one(aws_athena_workgroup.sales[0].configuration).result_configuration).output_location == "s3://aref-dev-sales-111122223333/athena-results/")
    error_message = "one query reads at most 100 MB, and a client cannot change that"
  }
  assert {
    condition = (aws_lambda_function.sales[0].image_uri == aws_lambda_function.pipeline[0].image_uri
      && tolist(aws_lambda_function.sales[0].image_config[0].command) == tolist(["sales_pipeline.handler.handler"])
    && aws_lambda_function.sales[0].environment[0].variables["SALES_BUCKET"] == "aref-dev-sales-111122223333")
    error_message = "the pipeline's own image with the sales command"
  }
  assert {
    condition = (aws_scheduler_schedule.sales[0].schedule_expression == "cron(0 1 * * ? *)"
      && aws_scheduler_schedule.sales[0].target[0].arn == aws_sfn_state_machine.sales[0].arn
      && jsondecode(aws_iam_role_policy.sales_schedule[0].policy).Statement[0].Action == ["states:StartExecution"]
    && jsondecode(aws_iam_role_policy.sales_schedule[0].policy).Statement[0].Resource == [aws_sfn_state_machine.sales[0].arn])
    error_message = "once a day, and the schedule may start this state machine only"
  }
  assert {
    condition = (toset([for a in aws_cloudwatch_metric_alarm.sales : a.metric_name]) == toset(["ExecutionsFailed", "ExecutionsTimedOut"])
    && alltrue([for a in aws_cloudwatch_metric_alarm.sales : a.threshold == 1 && tolist(a.alarm_actions) == tolist([aws_sns_topic.alarms.arn])]))
    error_message = "a failed, stopped, unbalanced or timed-out run rings the alarm"
  }
  assert {
    condition = (aws_s3_bucket_public_access_block.sales[0].restrict_public_buckets
      && aws_s3_bucket_versioning.sales[0].versioning_configuration[0].status == "Enabled"
    && [for r in aws_s3_bucket_lifecycle_configuration.sales[0].rule : r.expiration[0].days if r.id == "expire-query-results"] == [7])
    error_message = "private, versioned, query results deleted after 7 days"
  }
}

run "sales_state_machine" {
  command = apply
  variables {
    name                   = "aref-dev"
    sales_pipeline_enabled = true
  }
  assert {
    condition = (jsondecode(aws_sfn_state_machine.sales[0].definition).StartAt == "Start"
      && { for n, s in jsondecode(aws_sfn_state_machine.sales[0].definition).States : n => s.Next if s.Type == "Task" }
      == { Land = "Plan", Plan = "Planned", Silver = "Cleaned", Gold = "Balance", Balance = "Balanced", Publish = "Switched", Load = "Refresh",
    Refresh = "Refreshed", Fail = "Failed" })
    error_message = "the steps in the design's order"
  }
  assert {
    condition = alltrue([for n, s in jsondecode(aws_sfn_state_machine.sales[0].definition).States :
    s.Default == "NeedsAPerson" if s.Type == "Choice"])
    error_message = "any status the machine does not know ends the run as failed: nothing is published by default"
  }
  assert {
    condition = (jsondecode(aws_sfn_state_machine.sales[0].definition).States.Balanced.Choices
      == [{ Variable = "$.status", StringEquals = "balanced", Next = "Publish" }]
      && jsondecode(aws_sfn_state_machine.sales[0].definition).States.Refreshed.Choices
      == [{ Variable = "$.status", StringEquals = "refreshed", Next = "Done" }]
      && jsondecode(aws_sfn_state_machine.sales[0].definition).States.NeedsAPerson.Type == "Fail"
    && jsondecode(aws_sfn_state_machine.sales[0].definition).States.Failed.Type == "Fail")
    error_message = "only a balanced version reaches Publish, and a run that left something for a person fails after Refresh"
  }
  assert {
    condition = alltrue([for n, s in jsondecode(aws_sfn_state_machine.sales[0].definition).States :
      s.Parameters.Payload.step == lower(n) && s.Catch[0].Next == "Fail" && s.Catch[0].ResultPath == "$.failure"
    if s.Type == "Task" && n != "Fail"])
    error_message = "each task calls its own step and sends any error to Fail"
  }
}

run "sales_function_rights" {
  command = apply
  variables {
    name                   = "aref-dev"
    sales_pipeline_enabled = true
    permissions_boundary   = "aref-workload-boundary"
  }
  assert {
    condition = (toset(flatten([for s in jsondecode(aws_iam_role_policy.sales[0].policy).Statement : s.Action]))
    == toset(["s3:GetObject", "s3:PutObject", "s3:ListBucket", "logs:CreateLogStream", "logs:PutLogEvents"]))
    error_message = "read, write, log: no delete, no catalogue change, no model, no query"
  }
  assert {
    condition = (one([for s in jsondecode(aws_iam_role_policy.sales[0].policy).Statement : s if s.Sid == "AddToRawNeverReplace"]).Condition
      == { Null = { "s3:if-none-match" = "false" } }
      && !anytrue([for s in jsondecode(aws_iam_role_policy.sales[0].policy).Statement :
    anytrue([for r in s.Resource : endswith(r, "/raw/*") || endswith(r, "/ops/*") || endswith(r, "/ops/versions/*")]) if s.Sid == "WriteVersionsAndRecords"]))
    error_message = "raw can be added to and never replaced"
  }
  assert {
    condition = alltrue([for r in [aws_iam_role.sales[0], aws_iam_role.sales_sfn[0], aws_iam_role.sales_schedule[0]] :
    r.permissions_boundary == "arn:aws:iam::111122223333:policy/aref-workload-boundary"])
    error_message = "every role wears the boundary"
  }
}

run "sales_on_prod_pulls_devs_image" {
  command = apply
  variables {
    name                   = "aref-prod"
    sales_pipeline_enabled = true
    pipeline_image_tag     = ""
    pipeline_build_enabled = false
    pipeline_image_uri     = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-pipeline@sha256:0000000000000000000000000000000000000000000000000000000000000000"
  }
  assert {
    condition = (one([for s in jsondecode(aws_iam_role_policy.sales[0].policy).Statement : s if s.Sid == "PullTheImageDevBuilt"]).Resource
      == ["arn:aws:ecr:ap-south-1:111122223333:repository/aref-dev-pipeline"]
    && output.sales_databases.gold == "aref_prod_sales_gold")
    error_message = "prod runs the image dev built, on its own tables"
  }
}
