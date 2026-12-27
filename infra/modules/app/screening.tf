# Document screening (ADR-0048): what an upload must show before the pipeline opens it, and what
# every text must pass before it is stored. OFF by default: off, this file creates nothing and
# changes nothing in ingest.tf, so merging it changes no plan (tests/screening.tftest.hcl).
#
# On, an upload to incoming/ is announced three times, and the state machine waits for all of it:
#
#   S3 -> EventBridge -> state machine "created"   (ingest.tf)  carries the S3 version as well
#   S3 -> the ingest function                      S3's own event: who signed the upload. EventBridge's
#                                                  copy of the event names only the account.
#   GuardDuty Malware Protection for S3 -> EventBridge -> state machine "scanned"   the virus verdict
#
#   Route -> Door (asks every 10 s, ten minutes at most) -> Land -> ... -> Check -> Index
#
# Check then runs the three text checks: code patterns, the guardrail of guardrail.tf and one
# question to DeepSeek V3.2 (agentic_reporting/doc_screen.py).
#
# Cost when idle: zero. GuardDuty bills per object scanned and per GB, the guardrail per text unit,
# the model per token; nothing here runs until a file lands.
#
# The deploy role and the workload boundary need new rights before this can be switched on
# (infra/bootstrap is applied by the owner only; docs/runbooks/document_screening.md).

variable "document_screening_enabled" {
  description = "Screen every uploaded document before it is stored: approved senders, virus scan, three text checks, clash check (ADR-0048). false: nothing in screening.tf exists. Needs ingest_enabled, guardrail_enabled, a sender list and the bootstrap lines."
  type        = bool
  default     = false
}

variable "ingest_approved_senders" {
  description = "Who may upload: JSON text, S3 principal id -> the sender's name, e.g. {\"AROAEXAMPLEID\":\"finance\"}. Letter for letter; \"\" approves nobody. Marked sensitive because deploy logs are public."
  type        = string
  default     = ""
  sensitive   = true
}

variable "document_screening_daily_usd_cap" {
  description = "Dollars a day for the paid checks on documents, counted apart from the chat's daily cap (ADR-0044). Over it, uploads wait for the next day."
  type        = number
  default     = 0.5
  validation {
    condition     = var.document_screening_daily_usd_cap > 0 && var.document_screening_daily_usd_cap <= 5
    error_message = "document_screening_daily_usd_cap is more than 0 and at most 5 dollars a day."
  }
}

locals {
  screening_on       = var.document_screening_enabled && local.ingest_on
  screening_scan     = "${local.ingest_name}-scan"
  guardduty_rule_arn = "arn:aws:events:${local.region}:${local.account_id}:rule/DO-NOT-DELETE-AmazonGuardDutyMalwareProtectionS3*"
  screening_model    = "deepseek.v3.2" # the model the screen was measured with (docs/evidence/document_screening.md)
  # try(): text that is not a JSON object counts as no list at all, and the precondition below stops the plan
  approved_senders_count = nonsensitive(try(length(keys(jsondecode(var.ingest_approved_senders))), 0))
  # An id as AWS gives it to a user (AIDA...) or a role (AROA...), nothing after it, and a name in words.
  approved_senders_wrong = nonsensitive(try(length([for id, name in jsondecode(var.ingest_approved_senders) : id
  if !can(regex("^(AIDA|AROA)[A-Z0-9]+$", id)) || !can(regex("[[:alpha:]]", name)) || !can(tostring(name))]), 1))

  screening_env = { for k, v in {
    DOCUMENT_SCREENING      = "on"
    DOCUMENT_SCREEN_MODEL   = local.screening_model
    AR_GUARDRAIL_ID         = lookup(local.chat_guardrail_env, "AR_GUARDRAIL_ID", "")
    AR_GUARDRAIL_VERSION    = lookup(local.chat_guardrail_env, "AR_GUARDRAIL_VERSION", "")
    INGEST_APPROVED_SENDERS = var.ingest_approved_senders
    BUDGET_TABLE            = aws_dynamodb_table.budget.name
    SCREENING_DAILY_USD_CAP = tostring(var.document_screening_daily_usd_cap)
  } : k => v if local.screening_on }

  # A check that did not answer is retried like any other busy service, then the run fails.
  screening_retry = local.screening_on ? ["ScreenUnavailable"] : []
  # These give the same answer again: a missing right or setting, today's dollars spent, a refusal at the
  # door, a verdict that did not come in ten minutes, a new version with nothing to show. All of them end in Failed, so the alarm rings.
  screening_no_retry = (local.screening_on
  ? ["ScreenMisconfigured", "ScreenBudgetSpent", "DoorRefused", "DoorTimeout", "NothingToPublish"] : [])

  # --- the state machine's changes: laid over ingest_definition's states ---
  screening_states = { for name, state in {
    Route = {
      Type = "Choice"
      Choices = [
        { Variable = "$.event", StringEquals = "deleted", Next = "Remove" },
        { Variable = "$.event", StringEquals = "scanned", Next = "NoteScan" },
      ]
      Default = "Door"
    }
    NoteScan = merge(local.ingest_task, {
      Parameters = { FunctionName = local.ingest_fn_arn, Payload = {
        step = "note_scan", "bucket.$" = "$.bucket", "key.$" = "$.key", "version.$" = "$.version",
      "verdict.$" = "$.verdict" } }
      Next = "Noted"
    })
    Noted = { Type = "Succeed", Comment = "The virus verdict is written down; the upload's own run is waiting for it." }
    Door = merge(local.ingest_task, {
      Parameters = { FunctionName = local.ingest_fn_arn, Payload = { step = "door", "state.$" = "$" } }
      Next       = "DoorOpen"
    })
    DoorOpen = {
      Type    = "Choice"
      Choices = [{ Variable = "$.pending", BooleanEquals = true, Next = "WaitAtDoor" }]
      Default = "Land"
    }
    # The function gives up after ten minutes (door.POLLS): no verdict counts as not clean.
    WaitAtDoor = { Type = "Wait", Seconds = 10, Next = "Door" }
    Land = merge(local.ingest_task, {
      Parameters = { FunctionName = local.ingest_fn_arn, Payload = {
      step = "land", "bucket.$" = "$.bucket", "key.$" = "$.key", "size.$" = "$.size", "version.$" = "$.version" } }
      Next = "Changed"
    })
    Changed = {
      Type = "Choice"
      Choices = [
        { Variable = "$.status", StringEquals = "unchanged", Next = "Unchanged" },
        { Variable = "$.status", StringEquals = "superseded", Next = "Superseded" },
      ]
      Default = "Parse"
    }
    Superseded = { Type = "Succeed", Comment = "A newer upload replaced this one, or it was deleted: the newer one has a run of its own." }
  } : name => state if local.screening_on }
  screened_definition = merge(local.ingest_definition, {
    States = merge(local.ingest_definition.States, local.screening_states)
  })
}

# --- what must be true before it is switched on ------------------------------------------------

# Holds no value and calls no AWS: it only stops a plan that would screen with a part missing.
resource "terraform_data" "screening_is_complete" {
  count = var.document_screening_enabled ? 1 : 0
  lifecycle {
    precondition {
      condition     = local.ingest_on && var.guardrail_enabled
      error_message = "document_screening_enabled needs ingest_enabled (with its image) and guardrail_enabled: the guardrail is one of the three checks."
    }
    precondition {
      condition     = local.approved_senders_count > 0
      error_message = "document_screening_enabled needs ingest_approved_senders: a JSON object, S3 principal id -> name. With nobody on it every upload would be refused."
    }
    precondition {
      condition     = local.approved_senders_wrong == 0
      error_message = "ingest_approved_senders: every key is the id of a user (AIDA...) or a role (AROA...) with nothing after it, and every value is a name."
    }
  }
}

# --- the function's extra rights ---------------------------------------------------------------

resource "aws_iam_role_policy" "ingest_screening" {
  count = local.screening_on ? 1 : 0
  name  = "screen-documents"
  role  = aws_iam_role.ingest[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "AskTheScreeningModel", Effect = "Allow", Action = ["bedrock:InvokeModel"],
      Resource = ["arn:aws:bedrock:${local.region}::foundation-model/${local.screening_model}"] },
      { Sid = "ApplyTheOneGuardrail", Effect = "Allow", Action = ["bedrock:ApplyGuardrail"],
      Resource = [for g in aws_bedrock_guardrail.chat : g.guardrail_arn] },
      # The day's dollars for screening: one item a day of its own in the budget table.
      { Sid      = "CountTheDaysDollars", Effect = "Allow", Action = ["dynamodb:GetItem", "dynamodb:UpdateItem"],
        Resource = [aws_dynamodb_table.budget.arn],
      Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["screening#*"] } } },
      # An upload deleted while it waited must read as "gone" (404), not as "denied" (403).
      { Sid = "TellGoneFromDenied", Effect = "Allow", Action = ["s3:ListBucket"],
      Resource = [aws_s3_bucket.ingest[0].arn] },
    ]
  })
}

# --- who sent it: S3's own event, straight to the function ---------------------------------------

resource "aws_lambda_permission" "ingest_sender" {
  count          = local.screening_on ? 1 : 0
  statement_id   = "UploadsBucketTellsWhoSentIt"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.ingest[0].function_name
  principal      = "s3.amazonaws.com"
  source_arn     = aws_s3_bucket.ingest[0].arn
  source_account = local.account_id
}

# --- the virus scan ------------------------------------------------------------------------------

resource "aws_iam_role" "ingest_scan" {
  count = local.screening_on ? 1 : 0
  name  = local.screening_scan
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole",
      Principal = { Service = "malware-protection-plan.guardduty.amazonaws.com" },
    Condition = { StringEquals = { "aws:SourceAccount" = local.account_id } } }]
  })
  permissions_boundary = local.boundary_arn
}

# The rights AWS documents for this role (GuardDuty user guide, "Create or update IAM role
# policy"), less the two it does not need here: tagging objects (the verdict is read from the
# event, because an uploader could set a tag of that name) and KMS (the bucket uses AES256).
resource "aws_iam_role_policy" "ingest_scan" {
  count = local.screening_on ? 1 : 0
  name  = "scan-new-uploads"
  role  = aws_iam_role.ingest_scan[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      # GuardDuty keeps one EventBridge rule of its own, which tells it about new objects.
      { Sid      = "KeepGuardDutysOwnRule", Effect = "Allow",
        Action   = ["events:PutRule", "events:DeleteRule", "events:PutTargets", "events:RemoveTargets"],
        Resource = [local.guardduty_rule_arn],
      Condition = { StringLike = { "events:ManagedBy" = "malware-protection-plan.guardduty.amazonaws.com" } } },
      { Sid = "ReadGuardDutysOwnRule", Effect = "Allow", Action = ["events:DescribeRule", "events:ListTargetsByRule"],
      Resource = [local.guardduty_rule_arn] },
      { Sid    = "BucketEvents", Effect = "Allow",
        Action = ["s3:PutBucketNotification", "s3:GetBucketNotification", "s3:ListBucket"],
      Resource = [aws_s3_bucket.ingest[0].arn] },
      { Sid = "ProveTheRoleWorks", Effect = "Allow", Action = ["s3:PutObject"],
      Resource = ["${aws_s3_bucket.ingest[0].arn}/malware-protection-resource-validation-object"] },
      { Sid = "ReadUploads", Effect = "Allow", Action = ["s3:GetObject", "s3:GetObjectVersion"],
      Resource = ["${aws_s3_bucket.ingest[0].arn}/${local.ingest_prefix}*"] },
    ]
  })
}

resource "aws_guardduty_malware_protection_plan" "ingest" {
  count = local.screening_on ? 1 : 0
  role  = aws_iam_role.ingest_scan[0].arn
  protected_resource {
    s3_bucket {
      bucket_name     = aws_s3_bucket.ingest[0].id
      object_prefixes = [local.ingest_prefix]
    }
  }
  actions {
    tagging { status = "DISABLED" }
  }
  # after the bucket's own notification: both write the same setting
  depends_on = [aws_iam_role_policy.ingest_scan, aws_s3_bucket_notification.ingest]
}

resource "aws_cloudwatch_event_rule" "ingest_scanned" {
  count       = local.screening_on ? 1 : 0
  name        = "${local.ingest_name}-scanned"
  description = "GuardDuty's virus verdict on an upload under incoming/ is handed to the ingestion state machine."
  # Nobody can fake it: PutEvents refuses a source that starts with "aws.".
  event_pattern = jsonencode({
    source        = ["aws.guardduty"]
    "detail-type" = ["GuardDuty Malware Protection Object Scan Result"]
    detail = { s3ObjectDetails = {
      bucketName = [aws_s3_bucket.ingest[0].id]
      objectKey  = [{ prefix = local.ingest_prefix }]
    } }
  })
}

resource "aws_cloudwatch_event_target" "ingest_scanned" {
  count     = local.screening_on ? 1 : 0
  rule      = aws_cloudwatch_event_rule.ingest_scanned[0].name
  target_id = "ingest-state-machine"
  arn       = local.ingest_sfn_arn
  role_arn  = aws_iam_role.ingest_events[0].arn
  input_transformer {
    input_paths = {
      bucket  = "$.detail.s3ObjectDetails.bucketName"
      key     = "$.detail.s3ObjectDetails.objectKey"
      version = "$.detail.s3ObjectDetails.versionId"
      verdict = "$.detail.scanResultDetails.scanResultStatus"
    }
    input_template = "{\"event\":\"scanned\",\"bucket\":\"<bucket>\",\"key\":\"<key>\",\"version\":\"<version>\",\"verdict\":\"<verdict>\"}"
  }
}
