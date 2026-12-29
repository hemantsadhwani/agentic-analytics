# Offline checks of the tickets function (tickets.tf, ADR-0055): mock AWS, no account, no cost.
#   terraform -chdir=infra/modules/app init -backend=false && terraform -chdir=infra/modules/app test
# What they prove: off by default; one role reads the one named Jira secret, and only when it is named; the
# function's rights stop at the organisation's items; its address asks for a signature.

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
    condition = (length(aws_lambda_function.tickets) == 0 && length(aws_iam_role.tickets) == 0
      && length(aws_lambda_function_url.tickets) == 0 && length(aws_iam_role_policy.chat_tickets) == 0
    && length(aws_iam_role_policy.tickets) == 0 && length(aws_cloudwatch_log_group.tickets) == 0)
    error_message = "switched off (the default), tickets.tf creates nothing"
  }
  assert {
    condition     = length(local.tickets_env) == 0
    error_message = "off, no function's environment changes"
  }
}

run "a_secret_name_alone_switches_nothing_on" {
  command = plan
  variables { jira_secret_name = "aref-dev-jira" }
  assert {
    condition     = length(aws_iam_role_policy.tickets) == 0 && length(aws_lambda_function.tickets) == 0
    error_message = "without the tickets function nobody may read the Jira secret"
  }
}

run "on_without_jira" {
  command = apply
  variables {
    tickets_enabled      = true
    permissions_boundary = "aref-workload-boundary"
  }
  assert {
    condition = (aws_lambda_function.tickets[0].function_name == "aref-dev-tickets"
      && aws_lambda_function.tickets[0].handler == "agentic_reporting.agents.action.tickets_lambda.handler"
      && aws_lambda_function.tickets[0].filename == aws_lambda_function.chat.filename
      && aws_lambda_function_url.tickets[0].authorization_type == "AWS_IAM"
    && aws_iam_role.tickets[0].permissions_boundary == "arn:aws:iam::111122223333:policy/aref-workload-boundary")
    error_message = "the chat's own package with the tickets handler, a signed address, a role under the boundary"
  }
  assert {
    condition = (!strcontains(aws_iam_role_policy.tickets[0].policy, "secretsmanager")
    && !contains(keys(aws_lambda_function.tickets[0].environment[0].variables), "JIRA_SECRET_ID"))
    error_message = "Jira off: no secret is named, and none may be read"
  }
  assert {
    condition = (aws_lambda_function.chat.environment[0].variables["TICKETS_MCP_URL"] == "https://mockurlid0123.lambda-url.ap-south-1.on.aws/mcp"
      && aws_lambda_function.chat.environment[0].variables["STATE_TABLE"] == aws_lambda_function.tickets[0].environment[0].variables["STATE_TABLE"]
    && !contains(keys(aws_lambda_function.chat.environment[0].variables), "JIRA_SECRET_ID"))
    error_message = "the chat service knows the function's address and the same state table, and nothing of Jira"
  }
}

run "one_role_may_open_a_ticket_and_nobody_may_call_the_function_directly" {
  command = apply
  variables { tickets_enabled = true }
  assert {
    condition     = aws_lambda_function.tickets[0].environment[0].variables["TICKETS_WRITERS"] == join(",", local.tickets_writer_roles)
    error_message = "the function knows the roles that may open a ticket"
  }
  assert {
    condition     = !contains(local.tickets_writer_roles, aws_iam_role.chat.name)
    error_message = "the chat service reads a ticket's status and never opens a ticket"
  }
  assert {
    condition = alltrue([for s in data.aws_iam_policy_document.call_tickets[0].statement :
      anytrue([for c in s.condition : c.variable == "lambda:InvokedViaFunctionUrl" && c.values == tolist(["true"])])
    if contains(s.actions, "lambda:InvokeFunction")])
    error_message = "a direct call could bring an event with a made-up role, so nobody gets the right to one"
  }
}

run "on_with_jira_the_grants_are_no_wider" {
  command = apply
  variables {
    tickets_enabled  = true
    jira_secret_name = "aref-dev-jira"
  }
  assert {
    condition = ([for s in jsondecode(aws_iam_role_policy.tickets[0].policy).Statement : s if s.Sid == "ReadTheJiraSecret"] == [{
      Sid = "ReadTheJiraSecret", Effect = "Allow", Action = ["secretsmanager:GetSecretValue"],
    Resource = ["arn:aws:secretsmanager:ap-south-1:111122223333:secret:aref-dev-jira-??????"] }])
    error_message = "one action on the one named secret"
  }
  assert {
    condition = toset(flatten([for s in jsondecode(aws_iam_role_policy.tickets[0].policy).Statement : s.Action])) == toset([
    "dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "logs:CreateLogStream", "logs:PutLogEvents", "secretsmanager:GetSecretValue"])
    error_message = "the function may do these things and nothing else"
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.tickets[0].policy).Statement[0].Condition["ForAllValues:StringEquals"]["dynamodb:LeadingKeys"] == ["org"]
    error_message = "only the organisation's items, never a person's"
  }
  assert {
    condition     = aws_lambda_function.tickets[0].environment[0].variables["JIRA_SECRET_ID"] == "aref-dev-jira"
    error_message = "the function gets the secret's name, never its value"
  }
}

run "a_secret_of_somebody_else_is_refused" {
  command = plan
  variables { jira_secret_name = "other-product-jira" }
  expect_failures = [var.jira_secret_name]
}
