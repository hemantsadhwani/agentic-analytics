# The learning loop (ADR-0046): once a month, the words people used and the product did not know
# become names it knows, tested, for a few people first, with one number to go back.
#
#   EventBridge Scheduler  aref-<env>-learning-monthly
#        |  states:StartExecution (its own role)
#        v
#   state machine  aref-<env>-learning    group -> propose -> route -> test -> release
#        |  lambda:InvokeFunction, one step per call
#        v
#   aref-<env>-learning   the pipeline image with its own command (agentic_reporting.learning.handler)
#        |  reads the records people made (state table), writes under s3://<artifacts bucket>/learning/,
#        |  but never learning/yeses.json: only a person says yes to a word
#        v
#   the app reads learning/live.json (one number) and that version's file, at most once a minute
#
# One deployable, no new image, like ingest.tf: it exists only when the pipeline image does, and only
# with sign-in on, because only signed-in people can teach.
#
# Off by default: this file then creates nothing and gives the app no new setting, so merging it
# changes no plan. Switched on, it needs the bootstrap rights for secrets first (secrets_policy and
# the boundary's ReadAppSecrets, written for ADR-0044 and applied by the owner). The deploy role and
# the boundary already allow the rest (state machines came with ingest.tf, the schedule with
# pipeline.tf).
#
# Cost when idle: $0.40 a month, for the secret with the person key. A run is five short function calls
# and a few cents of model calls, capped in specs/learning.yaml (max_usd, max_share_of_day).

variable "learning_enabled" {
  description = "Learn new names for known things from how people ask (ADR-0046). false: nothing in learning.tf exists and the app behaves as before. Needs the pipeline image and sign-in."
  type        = bool
  default     = false
}

# The stop button. Turning learning_enabled off again would delete resources, and the deploy refuses
# every plan that deletes (infra/plan_guard.py). Paused, everything stays and nothing runs.
variable "learning_paused" {
  description = "Stop the loop without deleting anything: the app saves no words and reads no learned names, and the schedule is off. \"Forget everything\" still reaches the records."
  type        = bool
  default     = false
}

variable "learning_schedule" {
  description = "When the learning job runs (UTC). Monthly: the first of the month, 03:00."
  type        = string
  default     = "cron(0 3 1 * ? *)"
  validation {
    condition     = can(regex("^(cron|rate)\\(.+\\)$", var.learning_schedule))
    error_message = "learning_schedule is an EventBridge Scheduler expression, such as cron(0 3 1 * ? *)."
  }
}

variable "learning_draft_model" {
  description = "Bedrock model that drafts a change for one word. Code judges the draft."
  type        = string
  default     = "deepseek.v3.2"
  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9.:-]+$", var.learning_draft_model)) && !startswith(var.learning_draft_model, "apac.")
    error_message = "learning_draft_model is a Bedrock foundation-model id in this region, such as deepseek.v3.2."
  }
}

locals {
  learning_on      = var.learning_enabled && local.pipeline_on && local.auth_on
  learning_name    = "${local.name}-learning"
  learning_store   = "s3://${aws_s3_bucket.artifacts.id}/learning"
  learning_objects = "${aws_s3_bucket.artifacts.arn}/learning/*"
  learning_fn_arn  = local.learning_on ? aws_lambda_function.learning[0].arn : ""

  learning_model_arns = [for m in distinct([var.learning_draft_model, var.chat_model]) :
  "arn:aws:bedrock:${local.region}::foundation-model/${m}"]

  # What the app gets: nothing at all when the loop is off.
  chat_learning_env = !local.learning_on ? {} : {
    LEARNING_ENABLED       = var.learning_paused ? "paused" : "1" # paused: it only forgets
    LEARNING_STORE         = local.learning_store
    LEARNING_PERSON_KEY_ID = aws_secretsmanager_secret.learning_person_key[0].arn # its name, never the key
  }

  # --- the state machine's parts ---
  # The function raises named errors (agentic_reporting/learning/handler.py). The first retrier that
  # names the error wins, and States.ALL must come last. Every step can be repeated: what it did is
  # in a file, and the release knows its own run.
  learning_retry = [
    { ErrorEquals = ["Rejected", "Superseded", "ValueError"], MaxAttempts = 0 },
    { ErrorEquals = ["ProviderUnavailable", "ThrottlingException", "Lambda.TooManyRequestsException",
      "Lambda.ServiceException", "Lambda.AWSLambdaException", "Lambda.SdkClientException"],
    IntervalSeconds = 10, MaxAttempts = 5, BackoffRate = 2, JitterStrategy = "FULL", MaxDelaySeconds = 300 },
    { ErrorEquals = ["States.ALL"], IntervalSeconds = 10, MaxAttempts = 2, BackoffRate = 2 },
  ]
  learning_next = { group = "Propose", propose = "Route", route = "Test", test = "Release", release = "Done" }
  learning_steps = { for step, next in local.learning_next : title(step) => {
    Type     = "Task"
    Resource = "arn:aws:states:::lambda:invoke"
    # The execution's name is the run's name: a retried step finds the files of its own run.
    Parameters = { FunctionName = local.learning_fn_arn, Payload = { step = step, "run.$" = "$$.Execution.Name" } }
    ResultPath = null # the files hold the state; nothing is passed from step to step
    Retry      = local.learning_retry
    Catch = [
      { ErrorEquals = ["Superseded"], Next = "SomebodyElseReleased" },
      { ErrorEquals = ["States.ALL"], Next = "Failed" },
    ]
    Next = next
  } }
  learning_definition = {
    Comment        = "The learning loop (ADR-0046): one month of unknown words, five steps, one release or none."
    StartAt        = "Group"
    TimeoutSeconds = 3600
    States = merge(local.learning_steps, {
      Done = { Type = "Succeed" }
      SomebodyElseReleased = {
        Type    = "Succeed"
        Comment = "A person or another run moved the live version meanwhile. Nothing was released; the next run reads every record again."
      }
      Failed = { Type = "Fail", Error = "LearningFailed", Cause = "A step failed after its retries; the live names did not change. The function's log says which step and why." }
    })
  }
}

# --- the key of the scrambled person code -------------------------------------------------------

# Whoever has the records and a list of user ids still cannot say who is who without this key. A new
# key would count everybody as a new person, so it is made once and kept.
#
# It is always in Secrets Manager, whatever secrets_manager_enabled says, and nowhere else: "ephemeral"
# and "_wo" (write-only) mean that Terraform makes the value, hands it over, and writes it neither in
# its state nor in a plan. It is sent again only if secret_string_wo_version changes: leave that at 1.
ephemeral "random_password" "learning_person_key" {
  count   = local.learning_on ? 1 : 0
  length  = 48
  special = false
}

resource "aws_secretsmanager_secret" "learning_person_key" {
  count                   = local.learning_on ? 1 : 0
  name                    = "${local.name}-learning-person-key"
  description             = "The key that scrambles user ids in the learning loop's records."
  kms_key_id              = local.own_key_arn # null: the key AWS manages (capacity.tf)
  recovery_window_in_days = var.force_destroy ? 0 : 7
}

resource "aws_secretsmanager_secret_version" "learning_person_key" {
  count                    = local.learning_on ? 1 : 0
  secret_id                = aws_secretsmanager_secret.learning_person_key[0].id
  secret_string_wo         = ephemeral.random_password.learning_person_key[0].result
  secret_string_wo_version = 1
}

# --- what the app gains: it reads the live names, and never writes them ---------------------------

resource "aws_iam_role_policy" "chat_learning" {
  count = local.learning_on ? 1 : 0
  name  = "read-the-learned-names"
  role  = aws_iam_role.chat.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "ReadTheLearnedNames", Effect = "Allow", Action = ["s3:GetObject"],
        Resource = ["${aws_s3_bucket.artifacts.arn}/learning/live.json",
      "${aws_s3_bucket.artifacts.arn}/learning/versions/*"] },
      { Sid = "ReadThePersonKey", Effect = "Allow", Action = ["secretsmanager:GetSecretValue"],
      Resource = [aws_secretsmanager_secret.learning_person_key[0].arn] },
    ]
  })
}

# --- the function ------------------------------------------------------------------------------

resource "aws_cloudwatch_log_group" "learning" {
  count             = local.learning_on ? 1 : 0
  name              = "/aws/lambda/${local.learning_name}"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "learning" {
  count                = local.learning_on ? 1 : 0
  name                 = local.learning_name
  assume_role_policy   = data.aws_iam_policy_document.lambda_assume.json
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "learning" {
  count = local.learning_on ? 1 : 0
  name  = "least-privilege"
  role  = aws_iam_role.learning[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      # The shared part of the state table (its partition key is "org", store/dynamodb.py), and never a
      # person's own threads or memory. DynamoDB can limit a grant to a partition, not to one kind of
      # record in it: so this also covers the other shared records there, such as reports and past cases. The code asks
      # only for its own kind (learning/signals.py).
      { Sid      = "ReadTheRecordsPeopleMade", Effect = "Allow", Action = ["dynamodb:Query"],
        Resource = [aws_dynamodb_table.state[0].arn],
      Condition = { "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = ["org"] } } },
      { Sid = "VersionsRunsAndOwnerFiles", Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject"],
      Resource = [local.learning_objects] },
      # Who said yes to which word: written by a person's command, with that person's own rights. A deny
      # wins over every allow, so no later grant can let the job approve its own words.
      { Sid = "NeverSayYes", Effect = "Deny", Action = ["s3:PutObject"],
      Resource = ["${aws_s3_bucket.artifacts.arn}/learning/yeses.json"] },
      # No s3:prefix condition, on purpose: S3 answers a missing key 404 (not 403) only to a caller who may list the bucket unconditioned.
      { Sid = "TellMissingFromDenied", Effect = "Allow", Action = ["s3:ListBucket"],
      Resource = [aws_s3_bucket.artifacts.arn] },
      { Sid = "ReadWarehouse", Effect = "Allow", Action = ["s3:GetObject"],
      Resource = ["${aws_s3_bucket.artifacts.arn}/${local.sales_data_key}"] },
      { Sid = "DraftAndTestModels", Effect = "Allow", Action = ["bedrock:InvokeModel"], # Converse is authorised as InvokeModel
      Resource = local.learning_model_arns },
      { Sid = "BudgetCounter", Effect = "Allow", Action = ["dynamodb:UpdateItem", "dynamodb:GetItem"],
      Resource = [aws_dynamodb_table.budget.arn] },
      { Sid = "Logs", Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"],
      Resource = ["${aws_cloudwatch_log_group.learning[0].arn}:*"] },
    ]
  })
}

resource "aws_lambda_function" "learning" {
  count         = local.learning_on ? 1 : 0
  function_name = local.learning_name
  role          = aws_iam_role.learning[0].arn
  package_type  = "Image"
  image_uri     = local.pipeline_image        # the pipeline's image: same tag in dev, same digest in prod
  architectures = [var.pipeline_architecture] # it must match the image
  image_config { command = ["agentic_reporting.learning.handler.handler"] }
  memory_size = 2048
  timeout     = 900                 # the test step asks the real model some twenty questions
  ephemeral_storage { size = 1024 } # /tmp: the warehouse copy
  environment {
    variables = merge({
      LEARNING_STORE       = local.learning_store
      LEARNING_DRAFT_MODEL = var.learning_draft_model
      STATE_TABLE          = aws_dynamodb_table.state[0].name
      BUDGET_TABLE         = aws_dynamodb_table.budget.name
      DAILY_CALL_CAP       = tostring(local.size.public_calls)
      DAILY_USD_CAP        = tostring(local.size.usd_a_day) # the one cap everybody shares
      ARTIFACTS_BUCKET     = aws_s3_bucket.artifacts.id
      DATA_KEY             = local.sales_data_key
      LLM_PROVIDER         = "bedrock-converse"
      LLM_MODEL            = var.chat_model # the test asks the model the people get
      PYTHONIOENCODING     = "utf-8"
      ANTHROPIC_API_KEY    = "" # never the Anthropic API from here
    }, local.warehouse_reader_env)
  }
  depends_on = [aws_cloudwatch_log_group.learning, aws_iam_role_policy.learning,
  aws_ecr_repository_policy.pipeline, aws_iam_role_policy.learning_pull_shared]
}

# Prod runs dev's image: the role side of the pull, as for ingest.tf. The repository side needs no
# change: aref-prod-learning matches aref-prod-* (pipeline.tf, ecr_pull).
resource "aws_iam_role_policy" "learning_pull_shared" {
  count = local.learning_on && local.shared_image_repo_arn != "" ? 1 : 0
  name  = "pull-the-shared-image"
  role  = aws_iam_role.learning[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Sid = "PullTheImageDevBuilt", Effect = "Allow",
      Action = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"],
    Resource = [local.shared_image_repo_arn] }]
  })
}

# --- the state machine and its schedule -----------------------------------------------------------

resource "aws_iam_role" "learning_sfn" {
  count = local.learning_on ? 1 : 0
  name  = "${local.learning_name}-sfn"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole",
      Principal = { Service = "states.amazonaws.com" },
    Condition = { StringEquals = { "aws:SourceAccount" = local.account_id } } }]
  })
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "learning_sfn" {
  count = local.learning_on ? 1 : 0
  name  = "invoke-the-learning-function"
  role  = aws_iam_role.learning_sfn[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "InvokeTheLearningFunction", Effect = "Allow", Action = ["lambda:InvokeFunction"],
      Resource = [local.learning_fn_arn, "${local.learning_fn_arn}:*"] },
    ]
  })
}

# Standard, not Express: a run can take many minutes, and its full history stays for 90 days.
resource "aws_sfn_state_machine" "learning" {
  count      = local.learning_on ? 1 : 0
  name       = local.learning_name
  type       = "STANDARD"
  role_arn   = aws_iam_role.learning_sfn[0].arn
  definition = jsonencode(local.learning_definition)
  depends_on = [aws_iam_role_policy.learning_sfn]
}

resource "aws_iam_role" "learning_schedule" {
  count                = local.learning_on ? 1 : 0
  name                 = "${local.learning_name}-schedule"
  assume_role_policy   = data.aws_iam_policy_document.scheduler_assume.json
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "learning_schedule" {
  count = local.learning_on ? 1 : 0
  name  = "start-the-learning-state-machine"
  role  = aws_iam_role.learning_schedule[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Sid = "StartTheLearningRun", Effect = "Allow", Action = ["states:StartExecution"],
    Resource = [aws_sfn_state_machine.learning[0].arn] }]
  })
}

# The scheduler may, rarely, start two runs for one date. Both begin at the same live version, so
# one releases and the other ends in SomebodyElseReleased.
resource "aws_scheduler_schedule" "learning" {
  count                        = local.learning_on ? 1 : 0
  name                         = "${local.learning_name}-monthly"
  schedule_expression          = var.learning_schedule
  schedule_expression_timezone = "UTC"
  state                        = var.learning_paused ? "DISABLED" : "ENABLED"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_sfn_state_machine.learning[0].arn
    role_arn = aws_iam_role.learning_schedule[0].arn
    input    = jsonencode({})
    retry_policy { maximum_retry_attempts = 0 }
  }
}

resource "aws_cloudwatch_metric_alarm" "learning_failed" {
  count               = local.learning_on ? 1 : 0
  alarm_name          = "${local.learning_name}-failed"
  alarm_description   = "A learning run failed after its retries, ran out of time or was stopped. Read docs/runbooks/learning.md."
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching" # no run is not a failure
  alarm_actions       = [aws_sns_topic.alarms.arn]

  # Step Functions counts a run that failed, timed out or was stopped by hand in three different metrics.
  dynamic "metric_query" {
    for_each = { failed = "ExecutionsFailed", timed_out = "ExecutionsTimedOut", aborted = "ExecutionsAborted" }
    content {
      id = metric_query.key
      metric {
        namespace   = "AWS/States"
        metric_name = metric_query.value
        dimensions  = { StateMachineArn = aws_sfn_state_machine.learning[0].arn }
        period      = 300
        stat        = "Sum"
      }
    }
  }
  metric_query {
    id          = "not_finished"
    expression  = "FILL(failed, 0) + FILL(timed_out, 0) + FILL(aborted, 0)"
    label       = "Learning runs that did not finish"
    return_data = true
  }
}

# --- outputs (the runbook reads them) ---------------------------------------------------------------

output "learning_state_machine_arn" {
  value = local.learning_on ? aws_sfn_state_machine.learning[0].arn : null
}

output "learning_store" {
  description = "Where the learned names are: LEARNING_STORE for the command line (docs/runbooks/learning.md). null when off."
  value       = local.learning_on ? local.learning_store : null
}

output "learning_function" {
  description = "The learning function; it may be called with {\"check\": \"imports\"}. null when off."
  value       = local.learning_on ? aws_lambda_function.learning[0].function_name : null
}
