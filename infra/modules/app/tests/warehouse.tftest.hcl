# Offline checks of the sales warehouse (warehouse.tf, ADR-0050): mock AWS, no account, no cost.
# What they prove: off changes nothing, "load" fills the cluster while the site keeps its own file,
# "read" moves every reader at once, and a reader can never sign in as the owner.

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
  mock_resource "aws_dsql_cluster" {
    defaults = { identifier = "mockclusterid", arn = "arn:aws:dsql:ap-south-1:111122223333:cluster/mockclusterid" }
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

run "warehouse_off_by_default" {
  command = plan
  variables {
    name                   = "aref-dev"
    sales_pipeline_enabled = true
  }
  assert {
    condition = (length(aws_dsql_cluster.sales) == 0 && length(aws_iam_role_policy.warehouse_reader) == 0
      && length(aws_iam_role_policy.warehouse_owner) == 0 && local.sales_data_key == var.data_key
    && !contains(keys(aws_lambda_function.sales[0].environment[0].variables), "SALES_WAREHOUSE_URL"))
    error_message = "off: no cluster, no right, no setting"
  }
}

run "warehouse_needs_the_sales_pipeline" {
  command = plan
  variables {
    name            = "aref-dev"
    sales_warehouse = "load"
  }
  expect_failures = [var.sales_warehouse]
}

run "warehouse_load_fills_it_and_the_site_stays" {
  command = apply
  variables {
    name                   = "aref-dev"
    sales_pipeline_enabled = true
    sales_warehouse        = "load"
  }
  assert {
    condition     = aws_lambda_function.sales[0].environment[0].variables["SALES_WAREHOUSE_URL"] == "dsql://admin@mockclusterid.dsql.ap-south-1.on.aws"
    error_message = "the sales pipeline writes as the owner"
  }
  assert {
    condition = (!contains(keys(local.chat_env), "SALES_NAMES_KEY") && local.sales_data_key == var.data_key
    && !contains(keys(aws_lambda_function.pipeline[0].environment[0].variables), "SALES_WAREHOUSE_OWNER_URL"))
    error_message = "load: the site keeps its own file, and no forecast is written to the warehouse"
  }
  assert {
    condition = (local.chat_env["SALES_WAREHOUSE_URL"] == "dsql://aref_reader@mockclusterid.dsql.ap-south-1.on.aws"
    && aws_lambda_function.pipeline[0].environment[0].variables["SALES_WAREHOUSE_URL"] == local.chat_env["SALES_WAREHOUSE_URL"])
    error_message = "load after read: a forecast store that points to the warehouse can still be read"
  }
}

run "warehouse_read_moves_every_reader" {
  command = apply
  variables {
    name                   = "aref-dev"
    sales_pipeline_enabled = true
    sales_warehouse        = "read"
  }
  assert {
    condition = (local.chat_env["SALES_WAREHOUSE_URL"] == "dsql://aref_reader@mockclusterid.dsql.ap-south-1.on.aws"
      && local.chat_env["SALES_NAMES_KEY"] == "data/sales_names.sqlite"
    && aws_lambda_function.pipeline[0].environment[0].variables["DATA_KEY"] == "data/sales_names.sqlite")
    error_message = "read: names from the names file, numbers as the reader"
  }
  assert {
    condition     = alltrue([for policy in aws_iam_role_policy.warehouse_reader : !strcontains(policy.policy, "DbConnectAdmin")])
    error_message = "a reader never signs in as the owner"
  }
  assert {
    condition     = toset(keys(aws_iam_role_policy.warehouse_owner)) == toset(["sales", "pipeline"])
    error_message = "only the two writers sign in as the owner"
  }
}

run "warehouse_read_moves_the_two_optional_jobs_too" {
  command = apply
  variables {
    name                        = "aref-dev"
    sales_pipeline_enabled      = true
    sales_warehouse             = "read"
    learning_enabled            = true
    long_investigations_enabled = true
    service_image_uri           = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-service@sha256:1111111111111111111111111111111111111111111111111111111111111111"
  }
  assert {
    condition = (aws_lambda_function.long[0].environment[0].variables["SALES_WAREHOUSE_URL"] == local.chat_env["SALES_WAREHOUSE_URL"]
    && aws_lambda_function.long[0].environment[0].variables["SALES_NAMES_KEY"] == "data/sales_names.sqlite")
    error_message = "a long investigation reads the same numbers as the chat"
  }
  assert {
    condition = (aws_lambda_function.learning[0].environment[0].variables["SALES_WAREHOUSE_URL"] == local.chat_env["SALES_WAREHOUSE_URL"]
      && aws_lambda_function.learning[0].environment[0].variables["DATA_KEY"] == "data/sales_names.sqlite"
    && strcontains(aws_iam_role_policy.learning[0].policy, "data/sales_names.sqlite"))
    error_message = "the learning job tests its words on the same numbers as the chat"
  }
  assert {
    condition     = length(setsubtract(["long", "learning"], keys(aws_iam_role_policy.warehouse_reader))) == 0
    error_message = "both jobs may sign in as the reader"
  }
}
