# Offline checks of screening.tf (ADR-0048): mock AWS, no account, no cost.
# Off (the default): nothing is created and the ingestion pipeline is, value for value, the one
# before. On: the waiting door, the two extra events, the virus scan and grants no wider than named.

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

run "off_by_default_creates_nothing_and_changes_no_ingestion_setting" {
  command = apply
  variables {
    name              = "aref-dev"
    ingest_enabled    = true
    guardrail_enabled = true
  }
  assert {
    condition = (length(aws_guardduty_malware_protection_plan.ingest) == 0 && length(aws_iam_role.ingest_scan) == 0
      && length(aws_iam_role_policy.ingest_scan) == 0 && length(aws_iam_role_policy.ingest_screening) == 0
      && length(aws_lambda_permission.ingest_sender) == 0 && length(aws_cloudwatch_event_rule.ingest_scanned) == 0
    && length(aws_cloudwatch_event_target.ingest_scanned) == 0 && length(terraform_data.screening_is_complete) == 0)
    error_message = "switched off (the default), screening.tf creates nothing: merging it changes no plan"
  }
  assert {
    condition     = aws_sfn_state_machine.ingest[0].definition == jsonencode(local.ingest_definition)
    error_message = "off: the state machine is ingest.tf's own definition, unchanged"
  }
  # The whole live definition, as a fingerprint: made from the commit before this feature.
  assert {
    condition     = sha256(aws_sfn_state_machine.ingest[0].definition) == "e71448669cad4c149d997093cf3675b63af01a4d86b78980aa6babbbdb1cf5ab"
    error_message = "off: the state machine's text is, byte for byte, the one before ADR-0048"
  }
  assert {
    condition = (length(aws_s3_bucket_notification.ingest[0].lambda_function) == 0
      && toset(keys(aws_lambda_function.ingest[0].environment[0].variables)) == toset(["INGEST_STORE", "ARTIFACTS_BUCKET",
        "DATA_KEY", "INGEST_PARSER", "INGEST_VISION_MODEL", "INGEST_SECOND_MODEL", "EMBEDDER", "DOC_INDEX_BUCKET",
    "PYTHONIOENCODING", "ANTHROPIC_API_KEY"]))
    error_message = "off: no event straight to the function, and the function's environment as before"
  }
  assert {
    condition = (aws_cloudwatch_event_target.ingest["created"].input_transformer[0].input_template
      == "{\"event\":\"created\",\"bucket\":\"<bucket>\",\"key\":\"<key>\",\"size\":<size>}"
    && !contains(keys(aws_cloudwatch_event_target.ingest["created"].input_transformer[0].input_paths), "version"))
    error_message = "off: the created rule hands over what it did before"
  }
}

run "off_the_alarm_names_a_version_with_nothing_to_show" {
  command = apply
  variables {
    name           = "aref-dev"
    ingest_enabled = true
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.ingest_failed[0].alarm_description == "A document ingestion run failed after its retries, or nothing of a new version may be shown. Read the document's record (docs/records/) and the function's log."
    error_message = "off: the alarm names no part of document screening"
  }
}

run "on_with_everything_it_needs" {
  command = apply
  variables {
    name                       = "aref-dev"
    ingest_enabled             = true
    guardrail_enabled          = true
    document_screening_enabled = true
    ingest_approved_senders    = "{\"AROAEXAMPLEID\":\"finance\"}"
    permissions_boundary       = "aref-workload-boundary"
  }
  assert {
    condition = (nonsensitive(aws_lambda_function.ingest[0].environment[0].variables["DOCUMENT_SCREENING"]) == "on"
      && nonsensitive(aws_lambda_function.ingest[0].environment[0].variables["DOCUMENT_SCREEN_MODEL"]) == "deepseek.v3.2"
      && length([for name in keys(aws_lambda_function.ingest[0].environment[0].variables) : name if strcontains(name, "GUARDRAIL")]) == 0
      && !contains(keys(aws_lambda_function.ingest[0].environment[0].variables), "SALES_WAREHOUSE_URL")
      && nonsensitive(aws_lambda_function.ingest[0].environment[0].variables["INGEST_APPROVED_SENDERS"]) == "{\"AROAEXAMPLEID\":\"finance\"}"
    && nonsensitive(aws_lambda_function.ingest[0].environment[0].variables["INGEST_PARSER"]) == "own")
    error_message = "the function learns the switch, the model and the sender list, and nothing of a guardrail; it keeps the rest"
  }
  assert {
    condition = (toset(keys(jsondecode(aws_sfn_state_machine.ingest[0].definition).States)) == toset(concat(keys(local.ingest_definition.States),
    ["NoteScan", "Noted", "Door", "DoorOpen", "WaitAtDoor", "Superseded"])))
    error_message = "every state from before, and six more"
  }
  assert {
    condition = (jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Route.Default == "Door"
      && { for c in jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Route.Choices : c.StringEquals => c.Next } == { deleted = "Remove", scanned = "NoteScan" }
      && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Door.Next == "DoorOpen"
      && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Door.Parameters.Payload == { step = "door", "state.$" = "$" }
      && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.DoorOpen.Choices[0] == { Variable = "$.pending", BooleanEquals = true, Next = "WaitAtDoor" }
      && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.DoorOpen.Default == "Land"
    && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.WaitAtDoor == { Type = "Wait", Seconds = 10, Next = "Door" })
    error_message = "an upload reaches Land only through the door"
  }
  assert {
    condition = (jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Land.Parameters.Payload
      == { step = "land", "bucket.$" = "$.bucket", "key.$" = "$.key", "size.$" = "$.size", "version.$" = "$.version" }
      && { for c in jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Changed.Choices : c.StringEquals => c.Next } == { unchanged = "Unchanged", superseded = "Superseded" }
    && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Changed.Default == "Parse")
    error_message = "Land is told the exact S3 version; an upload replaced meanwhile ends quietly"
  }
  assert {
    condition = (jsondecode(aws_sfn_state_machine.ingest[0].definition).States.NoteScan.Parameters.Payload == { step = "note_scan", "bucket.$" = "$.bucket",
      "key.$" = "$.key", "version.$" = "$.version", "verdict.$" = "$.verdict" }
    && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.NoteScan.Next == "Noted" && jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Noted.Type == "Succeed")
    error_message = "a verdict is written down and that run ends"
  }
  assert {
    condition = alltrue([for n, s in jsondecode(aws_sfn_state_machine.ingest[0].definition).States :
      s.Retry[0].MaxAttempts == 0 && contains(s.Retry[1].ErrorEquals, "ScreenUnavailable")
      && s.Catch[0].Next == "Fail" && s.Catch[0].ResultPath == "$.failure"
    if s.Type == "Task" && n != "Fail"])
    error_message = "fail closed: a check that does not answer is retried, then the run goes to Fail and nothing is stored"
  }
  assert {
    condition = (aws_s3_bucket_notification.ingest[0].eventbridge
      && one(aws_s3_bucket_notification.ingest[0].lambda_function).lambda_function_arn == aws_lambda_function.ingest[0].arn
      && one(aws_s3_bucket_notification.ingest[0].lambda_function).filter_prefix == "incoming/"
      && aws_lambda_permission.ingest_sender[0].principal == "s3.amazonaws.com"
      && aws_lambda_permission.ingest_sender[0].source_arn == aws_s3_bucket.ingest[0].arn
    && aws_lambda_permission.ingest_sender[0].source_account == "111122223333")
    error_message = "S3 tells the function who sent an upload, and only this bucket of this account may"
  }
  assert {
    condition = (aws_cloudwatch_event_target.ingest["created"].input_transformer[0].input_paths["version"] == "$.detail.object.version-id"
      && jsondecode(replace(replace(replace(replace(aws_cloudwatch_event_target.ingest["created"].input_transformer[0].input_template,
      "<bucket>", "b"), "<key>", "incoming/public/a.pdf"), "<size>", "5"), "<version>", "v1"))
    == { event = "created", bucket = "b", key = "incoming/public/a.pdf", size = 5, version = "v1" })
    error_message = "the created rule also hands over the S3 version"
  }
  assert {
    condition = (jsondecode(aws_cloudwatch_event_rule.ingest_scanned[0].event_pattern) == {
      source        = ["aws.guardduty"]
      "detail-type" = ["GuardDuty Malware Protection Object Scan Result"]
      detail = { s3ObjectDetails = { bucketName = [aws_s3_bucket.ingest[0].id], objectKey = [{ prefix = "incoming/" }] } } }
      && jsondecode(aws_cloudwatch_event_target.ingest_scanned[0].input_transformer[0].input_template)
      == { event = "scanned", bucket = "<bucket>", key = "<key>", version = "<version>", verdict = "<verdict>" }
      && toset(keys(aws_cloudwatch_event_target.ingest_scanned[0].input_transformer[0].input_paths)) == toset(["bucket", "key", "version", "verdict"])
    && aws_cloudwatch_event_target.ingest_scanned[0].arn == aws_sfn_state_machine.ingest[0].arn)
    error_message = "GuardDuty's own event for this bucket reaches the state machine"
  }
  assert {
    condition = (aws_guardduty_malware_protection_plan.ingest[0].role == aws_iam_role.ingest_scan[0].arn
      && aws_guardduty_malware_protection_plan.ingest[0].protected_resource[0].s3_bucket[0].bucket_name == aws_s3_bucket.ingest[0].id
      && toset(aws_guardduty_malware_protection_plan.ingest[0].protected_resource[0].s3_bucket[0].object_prefixes) == toset(["incoming/"])
    && aws_guardduty_malware_protection_plan.ingest[0].actions[0].tagging[0].status == "DISABLED")
    error_message = "only uploads are scanned, and no tag is written: the verdict is read from the event"
  }
  assert {
    condition = (jsondecode(aws_iam_role.ingest_scan[0].assume_role_policy).Statement[0].Principal.Service == "malware-protection-plan.guardduty.amazonaws.com"
      && jsondecode(aws_iam_role.ingest_scan[0].assume_role_policy).Statement[0].Condition.StringEquals["aws:SourceAccount"] == "111122223333"
    && aws_iam_role.ingest_scan[0].permissions_boundary == "arn:aws:iam::111122223333:policy/aref-workload-boundary")
    error_message = "the scan role: GuardDuty for this account only, and it wears the boundary"
  }
  assert {
    condition = ({ for s in jsondecode(aws_iam_role_policy.ingest_scan[0].policy).Statement : s.Sid => s.Resource } == {
      KeepGuardDutysOwnRule = ["arn:aws:events:ap-south-1:111122223333:rule/DO-NOT-DELETE-AmazonGuardDutyMalwareProtectionS3*"]
      ReadGuardDutysOwnRule = ["arn:aws:events:ap-south-1:111122223333:rule/DO-NOT-DELETE-AmazonGuardDutyMalwareProtectionS3*"]
      BucketEvents          = ["arn:aws:s3:::mock"]
      ProveTheRoleWorks     = ["arn:aws:s3:::mock/malware-protection-resource-validation-object"]
      ReadUploads = ["arn:aws:s3:::mock/incoming/*"] }
      && jsondecode(aws_iam_role_policy.ingest_scan[0].policy).Statement[0].Condition
    == { StringLike = { "events:ManagedBy" = "malware-protection-plan.guardduty.amazonaws.com" } })
    error_message = "the scan role reads uploads and keeps GuardDuty's own rule, nothing else"
  }
  assert {
    condition = ({ for s in jsondecode(aws_iam_role_policy.ingest_screening[0].policy).Statement : s.Sid => [s.Action, s.Resource] } == {
      AskTheScreeningModel = [["bedrock:InvokeModel"], ["arn:aws:bedrock:ap-south-1::foundation-model/deepseek.v3.2"]]
      CountTheDaysDollars  = [["dynamodb:GetItem", "dynamodb:UpdateItem"], ["arn:aws:dynamodb:ap-south-1:111122223333:table/mock"]]
    TellGoneFromDenied = [["s3:ListBucket"], ["arn:aws:s3:::mock"]] })
    error_message = "the function gains one model, its own dollar counter and the listing of its own uploads bucket: no guardrail"
  }
}

run "a_refusal_a_person_must_see_ends_in_failed_and_is_not_tried_again" {
  command = apply
  variables {
    name                       = "aref-dev"
    ingest_enabled             = true
    guardrail_enabled          = true
    document_screening_enabled = true
    ingest_approved_senders    = "{\"AROAEXAMPLEID\":\"finance\"}"
  }
  assert {
    condition = alltrue([for name in ["Door", "Land", "Check", "Index"] :
      toset(["ScreenMisconfigured", "ScreenBudgetSpent", "DoorRefused", "DoorTimeout", "NothingToPublish", "Rejected"])
      == setintersection(toset(jsondecode(aws_sfn_state_machine.ingest[0].definition).States[name].Retry[0].ErrorEquals),
    toset(["ScreenMisconfigured", "ScreenBudgetSpent", "DoorRefused", "DoorTimeout", "NothingToPublish", "Rejected"]))])
    error_message = "a virus, an unknown sender, a missing right, a spent day and nothing to show are answers: no second try"
  }
  assert {
    condition = (jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Outcome.Default == "Failed"
      && one(jsondecode(aws_sfn_state_machine.ingest[0].definition).States.Outcome.Choices).StringEquals == "rejected"
    && aws_cloudwatch_metric_alarm.ingest_failed[0].metric_name == "ExecutionsFailed")
    error_message = "only the status rejected ends well: refused ends in Failed, and the alarm counts it"
  }
  assert {
    condition = (nonsensitive(aws_lambda_function.ingest[0].environment[0].variables["SCREENING_DAILY_USD_CAP"]) == "0.5"
    && nonsensitive(aws_lambda_function.ingest[0].environment[0].variables["BUDGET_TABLE"]) == aws_dynamodb_table.budget.name)
    error_message = "the paid checks have a daily limit of their own"
  }
}

run "a_name_or_an_arn_instead_of_an_id_stops_the_plan" {
  command = plan
  variables {
    name                       = "aref-dev"
    ingest_enabled             = true
    guardrail_enabled          = true
    document_screening_enabled = true
    ingest_approved_senders    = "{\"AROAEXAMPLEID:session\":\"finance\"}"
  }
  expect_failures = [terraform_data.screening_is_complete]
}

run "a_sender_without_a_name_stops_the_plan" {
  command = plan
  variables {
    name                       = "aref-dev"
    ingest_enabled             = true
    guardrail_enabled          = true
    document_screening_enabled = true
    ingest_approved_senders    = "{\"AROAEXAMPLEID\":\"\"}"
  }
  expect_failures = [terraform_data.screening_is_complete]
}

run "without_a_sender_list_the_plan_stops" {
  command = plan
  variables {
    name                       = "aref-dev"
    ingest_enabled             = true
    guardrail_enabled          = true
    document_screening_enabled = true
  }
  expect_failures = [terraform_data.screening_is_complete]
}

run "a_sender_list_that_is_not_json_stops_the_plan" {
  command = plan
  variables {
    name                       = "aref-dev"
    ingest_enabled             = true
    guardrail_enabled          = true
    document_screening_enabled = true
    ingest_approved_senders    = "finance"
  }
  expect_failures = [terraform_data.screening_is_complete]
}

run "it_does_not_need_the_guardrail" {
  command = plan
  variables {
    name                       = "aref-dev"
    ingest_enabled             = true
    document_screening_enabled = true
    ingest_approved_senders    = "{\"AROAEXAMPLEID\":\"finance\"}"
  }
  assert {
    condition     = length(aws_bedrock_guardrail.chat) == 0 && length(aws_iam_role_policy.ingest_screening) == 1
    error_message = "the second design asks no guardrail (ADR-0048), so it runs without one"
  }
}

# The clash check compares prices and sales with ours, so it reads where the live numbers are (ADR-0050).
run "with_the_warehouse_the_clash_check_reads_the_live_numbers" {
  command = apply
  variables {
    name                       = "aref-dev"
    ingest_enabled             = true
    document_screening_enabled = true
    ingest_approved_senders    = "{\"AROAEXAMPLEID\":\"finance\"}"
    sales_pipeline_enabled     = true
    sales_warehouse            = "read"
  }
  assert {
    condition = (nonsensitive(aws_lambda_function.ingest[0].environment[0].variables["SALES_WAREHOUSE_URL"]) == local.chat_env["SALES_WAREHOUSE_URL"]
      && nonsensitive(aws_lambda_function.ingest[0].environment[0].variables["DATA_KEY"]) == "data/sales_names.sqlite"
      && contains(keys(aws_iam_role_policy.warehouse_reader), "ingest")
    && !strcontains(aws_iam_role_policy.warehouse_reader["ingest"].policy, "DbConnectAdmin"))
    error_message = "the ingestion function signs in as the reader, and as nothing more"
  }
}

run "with_the_warehouse_and_screening_off_the_ingestion_function_reads_no_numbers" {
  command = apply
  variables {
    name                   = "aref-dev"
    ingest_enabled         = true
    sales_pipeline_enabled = true
    sales_warehouse        = "read"
  }
  assert {
    condition = (!contains(keys(aws_iam_role_policy.warehouse_reader), "ingest")
    && !contains(keys(aws_lambda_function.ingest[0].environment[0].variables), "SALES_WAREHOUSE_URL"))
    error_message = "off: no right and no setting that was not there before"
  }
}

run "without_ingestion_the_plan_stops_and_nothing_is_made" {
  command = plan
  variables {
    name                       = "aref-dev"
    guardrail_enabled          = true
    document_screening_enabled = true
    ingest_approved_senders    = "{\"AROAEXAMPLEID\":\"finance\"}"
  }
  expect_failures = [terraform_data.screening_is_complete]
}
