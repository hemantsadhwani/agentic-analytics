# Offline checks of document ingestion (ingest.tf, ADR-0038): mock AWS, no account, no cost.
#   terraform -chdir=infra/modules/app init -backend=false && terraform -chdir=infra/modules/app test
# What they prove: off by default (nothing created, so merging changes no plan); on, the function,
# the state machine, the trigger and every grant are the design's and no wider.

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

run "ingest_off_by_default_creates_nothing" {
  command = plan
  variables {
    name = "aref-dev"
  }
  assert {
    condition = (length(aws_s3_bucket.ingest) == 0 && length(aws_s3_bucket_notification.ingest) == 0
      && length(aws_s3_bucket_policy.ingest) == 0 && length(aws_s3_bucket_versioning.ingest) == 0
      && length(aws_lambda_function.ingest) == 0 && length(aws_cloudwatch_log_group.ingest) == 0
      && length(aws_sfn_state_machine.ingest) == 0
      && length(aws_cloudwatch_event_rule.ingest) == 0 && length(aws_cloudwatch_event_target.ingest) == 0
      && length(aws_iam_role.ingest) == 0 && length(aws_iam_role.ingest_sfn) == 0 && length(aws_iam_role.ingest_events) == 0
      && length(aws_iam_role_policy.ingest) == 0 && length(aws_iam_role_policy.ingest_sfn) == 0
      && length(aws_iam_role_policy.ingest_events) == 0 && length(aws_iam_role_policy.ingest_pull_shared) == 0
    && length(aws_iam_role_policy.chat_docs_index) == 0 && length(aws_cloudwatch_metric_alarm.ingest_failed) == 0)
    error_message = "switched off (the default), ingest.tf creates nothing: merging it changes no plan"
  }
  assert {
    condition     = output.ingest_bucket == null && output.ingest_state_machine_arn == null && output.ingest_function == null
    error_message = "outputs are null when ingestion is off"
  }
}

run "ingest_needs_the_pipeline_image" {
  command = plan
  variables {
    name               = "aref-dev"
    ingest_enabled     = true
    pipeline_image_tag = ""
  }
  assert {
    condition     = length(aws_lambda_function.ingest) == 0 && length(aws_sfn_state_machine.ingest) == 0 && length(aws_s3_bucket.ingest) == 0
    error_message = "no pipeline image: no ingest resource, even with the switch on"
  }
}

run "ingest_on_dev" {
  command = apply
  variables {
    name                 = "aref-dev"
    ingest_enabled       = true
    permissions_boundary = "aref-workload-boundary"
  }
  assert {
    condition = (aws_lambda_function.ingest[0].function_name == "aref-dev-ingest"
      && aws_sfn_state_machine.ingest[0].name == "aref-dev-ingest"
    && aws_s3_bucket.ingest[0].bucket == "aref-dev-docs-111122223333")
    error_message = "the names: aref-dev-ingest, and the uploads bucket aref-dev-docs-<account>"
  }
  assert {
    condition = (aws_lambda_function.ingest[0].package_type == "Image"
      && aws_lambda_function.ingest[0].image_uri == aws_lambda_function.pipeline[0].image_uri
      && tolist(aws_lambda_function.ingest[0].architectures) == tolist(["arm64"])
    && tolist(aws_lambda_function.ingest[0].image_config[0].command) == tolist(["agentic_reporting.ingest.handler.handler"]))
    error_message = "the pipeline's own image on arm64, with the ingest handler as its command"
  }
  assert {
    condition = (aws_lambda_function.ingest[0].memory_size == 2048 && aws_lambda_function.ingest[0].timeout == 300
    && aws_lambda_function.ingest[0].ephemeral_storage[0].size == 1024)
    error_message = "2048 MB, 300 s, 1 GB of /tmp by default"
  }
  assert {
    condition = (endswith(aws_lambda_function.ingest[0].environment[0].variables["INGEST_STORE"], "/docs")
      && startswith(aws_lambda_function.ingest[0].environment[0].variables["INGEST_STORE"], "s3://")
      && aws_lambda_function.ingest[0].environment[0].variables["EMBEDDER"] == "titan"
      && aws_lambda_function.ingest[0].environment[0].variables["DATA_KEY"] == aws_lambda_function.pipeline[0].environment[0].variables["DATA_KEY"]
      && aws_lambda_function.ingest[0].environment[0].variables["ARTIFACTS_BUCKET"] == aws_lambda_function.pipeline[0].environment[0].variables["ARTIFACTS_BUCKET"]
      && aws_lambda_function.ingest[0].environment[0].variables["INGEST_PARSER"] == "own"
      && aws_lambda_function.ingest[0].environment[0].variables["INGEST_VISION_MODEL"] == "apac.amazon.nova-lite-v1:0"
      && aws_lambda_function.ingest[0].environment[0].variables["INGEST_SECOND_MODEL"] == "qwen.qwen3-vl-235b-a22b"
    && aws_lambda_function.ingest[0].environment[0].variables["ANTHROPIC_API_KEY"] == "")
    error_message = "the store is the artifacts bucket's docs/ prefix, the chat's embedder, the pipeline's warehouse"
  }
  assert {
    condition     = aws_s3_bucket_notification.ingest[0].eventbridge
    error_message = "the uploads bucket sends its events to EventBridge"
  }
  assert {
    condition = (aws_s3_bucket_versioning.ingest[0].versioning_configuration[0].status == "Enabled"
      && aws_s3_bucket_public_access_block.ingest[0].block_public_acls && aws_s3_bucket_public_access_block.ingest[0].restrict_public_buckets
    && one(aws_s3_bucket_lifecycle_configuration.ingest[0].rule).noncurrent_version_expiration[0].noncurrent_days == 30)
    error_message = "private, versioned, old versions expire after 30 days"
  }
  assert {
    condition     = aws_sfn_state_machine.ingest[0].type == "STANDARD"
    error_message = "a Standard state machine (runs may wait minutes for a managed parser)"
  }
  assert {
    condition     = length(aws_sfn_state_machine.ingest[0].logging_configuration) == 0
    error_message = "no CloudWatch log delivery for the state machine (its own history and the function's log suffice)"
  }
  assert {
    condition = toset(keys(jsondecode(aws_sfn_state_machine.ingest[0].definition).States)) == toset([
      "Route", "Land", "Changed", "Unchanged", "Parse", "Parsed", "WaitForParser", "DescribePlan", "Describe",
    "DescribeMerge", "Chunk", "Check", "Index", "Indexed", "Remove", "Removed", "Fail", "Outcome", "RejectedFile", "Failed"])
    error_message = "the definition has exactly the design's states"
  }
  assert {
    condition = (jsondecode(aws_sfn_state_machine.ingest[0].definition).StartAt == "Route"
      && jsondecode(aws_sfn_state_machine.ingest[0].definition).TimeoutSeconds == 1800
      && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Route.Choices[0].Variable == "$.event"
      && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Route.Choices[0].StringEquals == "deleted"
      && !strcontains(aws_sfn_state_machine.ingest[0].definition, "detail")
      && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Route.Choices[0].Next == "Remove"
    && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Route.Default == "Land")
    error_message = "a delete goes to Remove, anything else to Land; the run stops at 30 minutes"
  }
  assert {
    condition = (jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Land.Parameters.Payload
      == { step = "land", "bucket.$" = "$.bucket", "key.$" = "$.key", "size.$" = "$.size" }
      && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Remove.Parameters.Payload
      == { step = "remove", "bucket.$" = "$.bucket", "key.$" = "$.key" }
      && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Land.Parameters.FunctionName == aws_lambda_function.ingest[0].arn
    && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Parsed.Choices[0].Next == "WaitForParser")
    error_message = "Land reads the bucket and key from the S3 event; Parse loops while the parser is pending"
  }
  assert {
    condition     = jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Describe.MaxConcurrency == var.ingest_map_concurrency
    error_message = "the Map runs at most ingest_map_concurrency model calls at once"
  }
  assert {
    condition = (jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Describe.Type == "Map"
      && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Describe.ItemsPath == "$.items"
      && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Describe.ResultPath == "$.results"
      && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Describe.ItemSelector.step == "describe_item"
    && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Describe.ItemSelector["item.$"] == "$$.Map.Item.Value")
    error_message = "the Map: one describe_item call per item, results in $.results for describe_merge"
  }
  assert {
    condition = alltrue([for n, s in jsondecode(aws_sfn_state_machine.ingest[0].definition).States :
      anytrue([for c in s.Catch : c.Next == "Fail" && c.ResultPath == "$.failure" && contains(c.ErrorEquals, "States.ALL")])
    if contains(["Task", "Map"], s.Type) && n != "Fail"])
    error_message = "every Task (and the Map) catches any error into $.failure and goes to Fail"
  }
  assert {
    condition = alltrue([for n, s in jsondecode(aws_sfn_state_machine.ingest[0].definition).States :
      s.Retry[0].MaxAttempts == 0 && contains(s.Retry[0].ErrorEquals, "Rejected")
      && contains(s.Retry[1].ErrorEquals, "Throttled") && s.Retry[1].JitterStrategy == "FULL"
    && s.Retry[2].ErrorEquals == ["States.ALL"] if s.Type == "Task" && n != "Fail"])
    error_message = "every Task: refusals never retried, throttles backed off with jitter, anything else twice"
  }
  assert {
    condition = (one(jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Fail.Catch).Next == "Failed"
      && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Fail.Next == "Outcome"
      && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Outcome.Choices[0].Next == "RejectedFile"
      && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.RejectedFile.Type == "Succeed"
    && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Failed.Type == "Fail")
    error_message = "a refused upload ends as a success (no alarm); any other failure ends in Failed"
  }
  assert {
    condition = (toset(keys(aws_cloudwatch_event_rule.ingest)) == toset(["created", "deleted"])
      && alltrue([for r in aws_cloudwatch_event_rule.ingest : jsondecode(r.event_pattern).source == ["aws.s3"]
        && jsondecode(r.event_pattern).detail.object.key == [{ prefix = "incoming/" }]
    && jsondecode(r.event_pattern).detail.bucket.name == [aws_s3_bucket.ingest[0].id]]))
    error_message = "two rules, both: S3 events, this bucket only, keys under incoming/ only"
  }
  assert {
    condition = (aws_cloudwatch_event_rule.ingest["created"].name == "aref-dev-ingest-created"
      && jsondecode(aws_cloudwatch_event_rule.ingest["created"].event_pattern)["detail-type"] == ["Object Created"]
    && !contains(keys(jsondecode(aws_cloudwatch_event_rule.ingest["created"].event_pattern).detail), "deletion-type"))
    error_message = "the created rule: uploads only"
  }
  assert {
    condition = (aws_cloudwatch_event_rule.ingest["deleted"].name == "aref-dev-ingest-deleted"
      && jsondecode(aws_cloudwatch_event_rule.ingest["deleted"].event_pattern)["detail-type"] == ["Object Deleted"]
    && jsondecode(aws_cloudwatch_event_rule.ingest["deleted"].event_pattern).detail["deletion-type"] == ["Delete Marker Created"])
    error_message = "the deleted rule: a person's delete (a delete marker) only, never a lifecycle expiry"
  }
  assert {
    condition = (aws_cloudwatch_event_target.ingest["created"].input_transformer[0].input_paths
      == tomap({ bucket = "$.detail.bucket.name", key = "$.detail.object.key", size = "$.detail.object.size" })
      && jsondecode(replace(replace(replace(aws_cloudwatch_event_target.ingest["created"].input_transformer[0].input_template,
      "<bucket>", "b"), "<key>", "incoming/public/a b.pdf"), "<size>", "22705"))
    == { event = "created", bucket = "b", key = "incoming/public/a b.pdf", size = 22705 })
    error_message = "the created target hands {event, bucket, key, size} with size a number"
  }
  assert {
    condition = (aws_cloudwatch_event_target.ingest["deleted"].input_transformer[0].input_paths
      == tomap({ bucket = "$.detail.bucket.name", key = "$.detail.object.key" })
      && jsondecode(replace(replace(aws_cloudwatch_event_target.ingest["deleted"].input_transformer[0].input_template,
    "<bucket>", "b"), "<key>", "incoming/public/a.pdf")) == { event = "deleted", bucket = "b", key = "incoming/public/a.pdf" })
    error_message = "the deleted target hands {event, bucket, key}"
  }
  assert {
    condition = (alltrue([for t in aws_cloudwatch_event_target.ingest : t.arn == aws_sfn_state_machine.ingest[0].arn
      && t.role_arn == aws_iam_role.ingest_events[0].arn])
      && one(jsondecode(aws_iam_role_policy.ingest_events[0].policy).Statement).Action == ["states:StartExecution"]
    && one(jsondecode(aws_iam_role_policy.ingest_events[0].policy).Statement).Resource == [aws_sfn_state_machine.ingest[0].arn])
    error_message = "both targets start the same state machine, with a role that may only start that one"
  }
  assert {
    condition = (one(jsondecode(aws_iam_role_policy.ingest_sfn[0].policy).Statement).Sid == "InvokeTheIngestFunction"
      && toset(one(jsondecode(aws_iam_role_policy.ingest_sfn[0].policy).Statement).Resource)
      == toset([aws_lambda_function.ingest[0].arn, "${aws_lambda_function.ingest[0].arn}:*"])
    && !strcontains(aws_iam_role_policy.ingest_sfn[0].policy, "logs:"))
    error_message = "the state machine's role may invoke the ingest function, nothing else (no log delivery)"
  }
  assert {
    condition = (!strcontains(aws_iam_role_policy.ingest[0].policy, "textract:")
    && !strcontains(aws_iam_role_policy.ingest[0].policy, "DataAutomation"))
    error_message = "parser own: no Textract and no Data Automation right"
  }
  assert {
    condition = (toset(one([for s in jsondecode(aws_iam_role_policy.ingest[0].policy).Statement : s.Resource if s.Sid == "VisionAndEmbeddingModels"]))
      == toset(concat(
        ["arn:aws:bedrock:ap-south-1:111122223333:inference-profile/apac.amazon.nova-lite-v1:0"],
        [for r in ["ap-south-1", "ap-southeast-1", "ap-southeast-2", "ap-northeast-1", "ap-northeast-2", "ap-northeast-3"] :
        "arn:aws:bedrock:${r}::foundation-model/amazon.nova-lite-v1:0"],
        ["arn:aws:bedrock:ap-south-1::foundation-model/qwen.qwen3-vl-235b-a22b",
    "arn:aws:bedrock:ap-south-1::foundation-model/amazon.titan-embed-text-v2:0"])))
    error_message = "defaults: the Nova Lite APAC profile here + Nova Lite in the six APAC regions, Qwen3-VL and Titan in region; nothing else"
  }
  assert {
    condition = (one([for s in jsondecode(aws_iam_role_policy.ingest[0].policy).Statement : s.Resource if s.Sid == "ReadUploads"]) == ["arn:aws:s3:::mock/incoming/*"]
      && one([for s in jsondecode(aws_iam_role_policy.ingest[0].policy).Statement : s.Resource if s.Sid == "DocsWorkspace"]) == ["arn:aws:s3:::mock/docs/*"]
    && one([for s in jsondecode(aws_iam_role_policy.ingest[0].policy).Statement : s.Resource if s.Sid == "ReadWarehouse"]) == ["arn:aws:s3:::mock/data/adventureworks.sqlite"])
    error_message = "reads uploads under incoming/ only, writes under docs/ only, reads the one warehouse file"
  }
  assert {
    condition = (one([for s in jsondecode(aws_iam_role_policy.chat_docs_index[0].policy).Statement : s.Resource if s.Sid == "ReadTheDocumentsIndex"]) == ["arn:aws:s3:::mock/docs/index/*"]
    && aws_iam_role_policy.chat_docs_index[0].role == aws_iam_role.chat.id)
    error_message = "the chat role may read the documents' index, and nothing else under docs/"
  }
  # No grant in this file is a wildcard action, and no S3 grant is on every resource.
  assert {
    condition = alltrue([for s in concat(
      jsondecode(aws_iam_role_policy.ingest[0].policy).Statement,
      jsondecode(aws_iam_role_policy.ingest_sfn[0].policy).Statement,
      jsondecode(aws_iam_role_policy.ingest_events[0].policy).Statement,
      jsondecode(aws_iam_role_policy.chat_docs_index[0].policy).Statement) :
      alltrue([for a in s.Action : !contains(["*", "s3:*", "bedrock:*", "states:*", "lambda:*", "logs:*"], a)])
    && (anytrue([for a in s.Action : startswith(a, "s3:")]) ? !contains(s.Resource, "*") : true)])
    error_message = "no Action * or service:*, and no S3 statement on Resource *"
  }
  assert {
    condition = alltrue([for r in [aws_iam_role.ingest[0], aws_iam_role.ingest_sfn[0], aws_iam_role.ingest_events[0]] :
    r.permissions_boundary == "arn:aws:iam::111122223333:policy/aref-workload-boundary"])
    error_message = "every role in ingest.tf wears the boundary"
  }
  assert {
    condition = (aws_cloudwatch_metric_alarm.ingest_failed[0].namespace == "AWS/States"
      && aws_cloudwatch_metric_alarm.ingest_failed[0].metric_name == "ExecutionsFailed"
      && aws_cloudwatch_metric_alarm.ingest_failed[0].dimensions["StateMachineArn"] == aws_sfn_state_machine.ingest[0].arn
      && aws_cloudwatch_metric_alarm.ingest_failed[0].threshold == 1 && aws_cloudwatch_metric_alarm.ingest_failed[0].period == 300
      && aws_cloudwatch_metric_alarm.ingest_failed[0].treat_missing_data == "notBreaching"
    && tolist(aws_cloudwatch_metric_alarm.ingest_failed[0].alarm_actions) == tolist([aws_sns_topic.alarms.arn]))
    error_message = "one failed run in 5 minutes alarms on the module's alarm topic"
  }
  assert {
    condition     = length(aws_iam_role_policy.ingest_pull_shared) == 0
    error_message = "dev pulls from its own repository; no extra pull right"
  }
  assert {
    condition = (output.ingest_bucket == aws_s3_bucket.ingest[0].id && output.ingest_function == "aref-dev-ingest"
    && output.ingest_state_machine_arn == aws_sfn_state_machine.ingest[0].arn)
    error_message = "the outputs the runbook reads"
  }
}

run "ingest_textract_grants_textract_only" {
  command = apply
  variables {
    name           = "aref-dev"
    ingest_enabled = true
    ingest_parser  = "textract"
  }
  assert {
    condition = (toset(one([for s in jsondecode(aws_iam_role_policy.ingest[0].policy).Statement : s.Action if s.Sid == "TextractAnalysis"]))
      == toset(["textract:StartDocumentAnalysis", "textract:GetDocumentAnalysis"])
    && !strcontains(aws_iam_role_policy.ingest[0].policy, "DataAutomation"))
    error_message = "parser textract: the two async analysis actions, no Data Automation"
  }
  assert {
    condition     = aws_lambda_function.ingest[0].environment[0].variables["INGEST_PARSER"] == "textract"
    error_message = "the function is told which parser"
  }
}

run "ingest_bda_grants_data_automation_only" {
  command = apply
  variables {
    name                   = "aref-dev"
    ingest_enabled         = true
    ingest_parser          = "bda"
    ingest_bda_project_arn = "arn:aws:bedrock:ap-south-1:111122223333:data-automation-project/abc123"
    ingest_bda_profile_arn = "arn:aws:bedrock:ap-south-1:111122223333:data-automation-profile/apac.data-automation-v1"
  }
  assert {
    condition = (toset(one([for s in jsondecode(aws_iam_role_policy.ingest[0].policy).Statement : s.Resource if s.Sid == "DataAutomationStart"]))
      == toset([var.ingest_bda_project_arn, var.ingest_bda_profile_arn])
      && one([for s in jsondecode(aws_iam_role_policy.ingest[0].policy).Statement : s.Resource if s.Sid == "DataAutomationStatus"])
      == ["arn:aws:bedrock:ap-south-1:111122223333:data-automation-invocation/*"]
    && !strcontains(aws_iam_role_policy.ingest[0].policy, "textract:"))
    error_message = "parser bda: start on the project and profile, status on this account's invocations, no Textract"
  }
}

run "ingest_in_region_models_only_without_a_profile" {
  command = apply
  variables {
    name                = "aref-dev"
    ingest_enabled      = true
    ingest_vision_model = "google.gemma-3-12b-it"
    ingest_second_model = ""
  }
  assert {
    condition = (one([for s in jsondecode(aws_iam_role_policy.ingest[0].policy).Statement : s.Resource if s.Sid == "VisionAndEmbeddingModels"])
    == ["arn:aws:bedrock:ap-south-1::foundation-model/google.gemma-3-12b-it", "arn:aws:bedrock:ap-south-1::foundation-model/amazon.titan-embed-text-v2:0"])
    error_message = "no apac. id and no second model: two foundation models in this region, nothing in other regions"
  }
}

run "second_reader_must_be_another_vendor" {
  command = plan
  variables {
    name                = "aref-dev"
    ingest_vision_model = "apac.amazon.nova-lite-v1:0"
    ingest_second_model = "amazon.nova-pro-v1:0"
  }
  expect_failures = [var.ingest_second_model]
}

run "second_reader_same_vendor_in_region_is_refused_too" {
  command = plan
  variables {
    name                = "aref-dev"
    ingest_vision_model = "google.gemma-3-12b-it"
    ingest_second_model = "google.gemma-3-27b-it"
  }
  expect_failures = [var.ingest_second_model]
}

run "prod_ingest_runs_dev_image_by_digest" {
  command = apply
  variables {
    name                   = "aref-prod"
    ingest_enabled         = true
    pipeline_build_enabled = false
    pipeline_image_tag     = ""
    pipeline_image_uri     = "111122223333.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-pipeline@sha256:0000000000000000000000000000000000000000000000000000000000000000"
  }
  assert {
    condition     = aws_lambda_function.ingest[0].image_uri == var.pipeline_image_uri && aws_lambda_function.ingest[0].function_name == "aref-prod-ingest"
    error_message = "prod ingests with exactly the digest dev ran"
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.ingest_pull_shared[0].policy).Statement[0].Resource == ["arn:aws:ecr:ap-south-1:111122223333:repository/aref-dev-pipeline"]
    error_message = "prod's ingest role may pull from dev's pipeline repository, and only that one"
  }
}

run "ingest_parser_must_be_known" {
  command = plan
  variables {
    name          = "aref-dev"
    ingest_parser = "magic"
  }
  expect_failures = [var.ingest_parser]
}

run "ingest_bda_needs_its_arns" {
  command = plan
  variables {
    name           = "aref-dev"
    ingest_enabled = true
    ingest_parser  = "bda"
  }
  expect_failures = [var.ingest_bda_project_arn, var.ingest_bda_profile_arn]
}
