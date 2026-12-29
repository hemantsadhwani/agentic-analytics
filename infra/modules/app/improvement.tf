# The improvement team (ADR-0058): recorded failures become typed diagnoses here, on AWS. The tests and the
# fixes are written on the other side, in GitHub Actions (.github/workflows/improve.yml).
#
#   weekly, or a person: {"run": "<id>"}
#        v
#   state machine  aref-<env>-improve     improvement.asl.json.tftpl, the file the tests run too
#        | lambda:InvokeFunction: collect, then diagnose
#        v
#   aref-<env>-improve    the chat's own package with another handler
#        | reads   feedback/<day>.jsonl and the Operations records (steps, times, errors: no text of a person)
#        | writes  improvement/groups/ and improvement/diagnoses/<run>/
#        v
#   GitHub Actions, started by hand, as the role aref-<env>-improve-repair: reads the diagnoses only
#
# Two sides, two sets of rights. This side has no way to reach the repository: no token, no secret. The other
# side cannot read a feedback file or a trace.
#
# Off (the default), this file creates nothing.

variable "improvement_enabled" {
  description = "The improvement team's weekly run on AWS (ADR-0058). false: nothing of it exists. Needs the sign-in's state table."
  type        = bool
  default     = false
}

variable "improvement_github_subject" {
  description = "Who may take the role that reads the diagnoses: the OIDC subject of the repository, repo:OWNER/REPO or repo:OWNER@OWNER_ID/REPO@REPO_ID, as in infra/bootstrap. Empty: that role does not exist. Branch main only."
  type        = string
  default     = ""
  validation {
    condition     = var.improvement_github_subject == "" || can(regex("^repo:[A-Za-z0-9-]+(@[0-9]+)?/[A-Za-z0-9._-]+(@[0-9]+)?$", var.improvement_github_subject))
    error_message = "improvement_github_subject: repo:OWNER/REPO or repo:OWNER@OWNER_ID/REPO@REPO_ID, no wildcards, no tail."
  }
}

locals {
  improve_on        = var.improvement_enabled && local.auth_on
  improve_repair_on = local.improve_on && var.improvement_github_subject != ""
  improve_name      = "${local.name}-improve"
  improve_timeout   = 600 # seconds of one step: at most ten groups, five at once
  improve_sfn_arn   = local.improve_on ? aws_sfn_state_machine.improve[0].arn : ""
  improve_diagnoses = "improvement/diagnoses"
  # Named in agents/improvement/ask.py, not by a variable: Gemma diagnoses, DeepSeek repairs.
  improve_gemma    = "arn:aws:bedrock:${local.region}::foundation-model/google.gemma-3-12b-it"
  improve_deepseek = "arn:aws:bedrock:${local.region}::foundation-model/deepseek.v3.2"
}

# --- the function ------------------------------------------------------------------------------

resource "aws_cloudwatch_log_group" "improve" {
  count             = local.improve_on ? 1 : 0
  name              = "/aws/lambda/${local.improve_name}"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "improve" {
  count                = local.improve_on ? 1 : 0
  name                 = local.improve_name
  assume_role_policy   = data.aws_iam_policy_document.lambda_assume.json
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "improve" {
  count = local.improve_on ? 1 : 0
  name  = "least-privilege"
  role  = aws_iam_role.improve[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "NameAndDiagnose", Effect = "Allow", Action = ["bedrock:InvokeModel"], # Converse is authorised as InvokeModel
      Resource = [local.improve_gemma] },
      # Only what everybody shares ("org" and its parts): never the rows of a person ("u:<id>").
      { Sid      = "ReadTheOperationsRecords", Effect = "Allow", Action = ["dynamodb:Query"],
        Resource = [aws_dynamodb_table.state[0].arn],
      Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["org", "org.*"] } } },
      { Sid = "BudgetCounter", Effect = "Allow", Action = ["dynamodb:UpdateItem", "dynamodb:GetItem"],
      Resource = [aws_dynamodb_table.budget.arn] },
      { Sid = "ReadFeedbackAndGroups", Effect = "Allow", Action = ["s3:GetObject"],
      Resource = ["${aws_s3_bucket.artifacts.arn}/feedback/*", "${aws_s3_bucket.artifacts.arn}/improvement/groups/*"] },
      { Sid = "WriteGroupsAndDiagnoses", Effect = "Allow", Action = ["s3:PutObject"],
      Resource = ["${aws_s3_bucket.artifacts.arn}/improvement/groups/*", "${aws_s3_bucket.artifacts.arn}/${local.improve_diagnoses}/*"] },
      { Sid = "TellMissingFromDenied", Effect = "Allow", Action = ["s3:ListBucket"], # as in api.tf: a day without a file
      Resource = [aws_s3_bucket.artifacts.arn] },
      { Sid = "Logs", Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"],
      Resource = ["${aws_cloudwatch_log_group.improve[0].arn}:*"] },
    ]
  })
}

# Same zip as the chat; another handler. One call is one step of one run.
resource "aws_lambda_function" "improve" {
  count            = local.improve_on ? 1 : 0
  function_name    = local.improve_name
  role             = aws_iam_role.improve[0].arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "agentic_reporting.agents.improvement.handler.handler"
  filename         = var.chat_lambda_zip
  source_code_hash = filebase64sha256(var.chat_lambda_zip)
  memory_size      = 1024
  timeout          = local.improve_timeout
  environment {
    variables = merge({
      IMPROVEMENT_STORE    = "s3://${aws_s3_bucket.artifacts.id}"
      STATE_TABLE          = aws_dynamodb_table.state[0].name
      BUDGET_TABLE         = aws_dynamodb_table.budget.name
      DAILY_CALL_CAP       = tostring(local.size.public_calls)
      DAILY_USD_CAP        = tostring(local.size.usd_a_day)
      MODEL_READ_TIMEOUT_S = "25"
      MODEL_ATTEMPTS       = "2"
      PYTHONIOENCODING     = "utf-8"
      ANTHROPIC_API_KEY    = ""
    }, local.observability_env)
  }
  depends_on = [aws_cloudwatch_log_group.improve, aws_iam_role_policy.improve]
}

# --- the state machine -------------------------------------------------------------------------

resource "aws_iam_role" "improve_sfn" {
  count = local.improve_on ? 1 : 0
  name  = "${local.improve_name}-sfn"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole",
      Principal = { Service = "states.amazonaws.com" },
    Condition = { StringEquals = { "aws:SourceAccount" = local.account_id } } }]
  })
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "improve_sfn" {
  count = local.improve_on ? 1 : 0
  name  = "invoke-the-step-function"
  role  = aws_iam_role.improve_sfn[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Sid = "InvokeTheStepFunction", Effect = "Allow", Action = ["lambda:InvokeFunction"],
    Resource = [aws_lambda_function.improve[0].arn] }]
  })
}

resource "aws_sfn_state_machine" "improve" {
  count    = local.improve_on ? 1 : 0
  name     = local.improve_name
  type     = "STANDARD"
  role_arn = aws_iam_role.improve_sfn[0].arn
  definition = templatefile("${path.module}/improvement.asl.json.tftpl", {
    function_arn = aws_lambda_function.improve[0].arn
    step_seconds = local.improve_timeout + 30
    run_seconds  = 3600
  })
  depends_on = [aws_iam_role_policy.improve_sfn]
}

# --- every Monday ------------------------------------------------------------------------------

resource "aws_iam_role" "improve_schedule" {
  count                = local.improve_on ? 1 : 0
  name                 = "${local.improve_name}-schedule"
  assume_role_policy   = data.aws_iam_policy_document.scheduler_assume.json
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "improve_schedule" {
  count = local.improve_on ? 1 : 0
  name  = "start-the-improvement-run"
  role  = aws_iam_role.improve_schedule[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Sid = "StartTheImprovementRun", Effect = "Allow", Action = ["states:StartExecution"],
    Resource = [local.improve_sfn_arn] }]
  })
}

resource "aws_scheduler_schedule" "improve" {
  count                        = local.improve_on ? 1 : 0
  name                         = "${local.improve_name}-weekly"
  schedule_expression          = "cron(0 4 ? * MON *)"
  schedule_expression_timezone = "UTC"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = local.improve_sfn_arn
    role_arn = aws_iam_role.improve_schedule[0].arn
    # The scheduler fills in its own id for each start. Not jsonencode: that would write < and > as codes.
    input = "{\"run\": \"weekly-<aws.scheduler.execution-id>\"}"
  }
}

# --- the alarm ---------------------------------------------------------------------------------

resource "aws_cloudwatch_metric_alarm" "improve" {
  for_each            = local.improve_on ? { failed = "ExecutionsFailed", timed-out = "ExecutionsTimedOut" } : {}
  alarm_name          = "${local.improve_name}-${each.key}"
  alarm_description   = "A run of the improvement team did not end. Nothing is lost: start it again (agentic_reporting/agents/improvement/README.md)."
  namespace           = "AWS/States"
  metric_name         = each.value
  dimensions          = { StateMachineArn = local.improve_sfn_arn }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
}

# --- the other side: what the GitHub workflow may do on AWS ----------------------------------------

# It reads the diagnoses and calls the two models. No feedback file, no table, no write anywhere.
resource "aws_iam_role" "improve_repair" {
  count       = local.improve_repair_on ? 1 : 0
  name        = "${local.improve_name}-repair"
  description = "GitHub Actions, improve.yml on main: read the diagnoses, call two models."
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRoleWithWebIdentity",
      # Made by infra/bootstrap; one per account.
      Principal = { Federated = "arn:aws:iam::${local.account_id}:oidc-provider/token.actions.githubusercontent.com" },
      Condition = { StringEquals = { # exact: no other repository, branch, fork or pull request
        "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
        "token.actions.githubusercontent.com:sub" = "${var.improvement_github_subject}:ref:refs/heads/main"
    } } }]
  })
  max_session_duration = 3600
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "improve_repair" {
  count = local.improve_repair_on ? 1 : 0
  name  = "read-diagnoses-and-call-two-models"
  role  = aws_iam_role.improve_repair[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "ReadDiagnoses", Effect = "Allow", Action = ["s3:GetObject"],
      Resource = ["${aws_s3_bucket.artifacts.arn}/${local.improve_diagnoses}/*"] },
      { Sid      = "ListDiagnoses", Effect = "Allow", Action = ["s3:ListBucket"],
        Resource = [aws_s3_bucket.artifacts.arn],
      Condition = { StringLike = { "s3:prefix" = ["${local.improve_diagnoses}/*"] } } },
      { Sid = "WriteTestsAndFixes", Effect = "Allow", Action = ["bedrock:InvokeModel"],
      Resource = [local.improve_gemma, local.improve_deepseek] },
    ]
  })
}

# --- outputs -------------------------------------------------------------------------------------

output "improvement_state_machine_arn" {
  value = local.improve_on ? local.improve_sfn_arn : null
}

output "improvement_repair_role_arn" {
  description = "The repository variable AWS_IMPROVE_ROLE_ARN."
  value       = local.improve_repair_on ? aws_iam_role.improve_repair[0].arn : null
}
