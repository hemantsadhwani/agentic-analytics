# The nightly feedback file (ADR-0056): one small Lambda and its schedule.
#
#   EventBridge Scheduler (00:20 UTC) ── aref-<env>-feedback-export ── reads the state table
#                                                                  └── writes feedback/YYYY-MM-DD.jsonl
#
# Its own function, although the chat zip is the same: every function we have can call a model or read
# more tables, and this one may only read signals and write files under feedback/.
# Cost: one short call a night, well inside the free tier.

locals {
  feedback_prefix = "feedback" # feedback_export.py FOLDER
}

resource "aws_cloudwatch_log_group" "feedback_export" {
  count             = local.auth_on ? 1 : 0
  name              = "/aws/lambda/${local.name}-feedback-export"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "feedback_export" {
  count                = local.auth_on ? 1 : 0
  name                 = "${local.name}-feedback-export"
  assume_role_policy   = data.aws_iam_policy_document.lambda_assume.json
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "feedback_export" {
  count = local.auth_on ? 1 : 0
  name  = "least-privilege"
  role  = aws_iam_role.feedback_export[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      # Only what everybody shares ("org"): never a person's own items (threads, terms, past questions).
      { Sid      = "ReadTheSignals", Effect = "Allow", Action = "dynamodb:Query",
        Resource = aws_dynamodb_table.state[0].arn,
      Condition = { "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = ["org"] } } },
      { Sid = "WriteTheNightlyFile", Effect = "Allow", Action = "s3:PutObject",
      Resource = "${aws_s3_bucket.artifacts.arn}/${local.feedback_prefix}/*" },
      { Sid = "Logs", Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"],
      Resource = "${aws_cloudwatch_log_group.feedback_export[0].arn}:*" },
    ]
  })
}

resource "aws_lambda_function" "feedback_export" {
  count            = local.auth_on ? 1 : 0
  function_name    = "${local.name}-feedback-export"
  role             = aws_iam_role.feedback_export[0].arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "agentic_reporting.core.feedback_export.handler"
  filename         = var.chat_lambda_zip
  source_code_hash = filebase64sha256(var.chat_lambda_zip)
  memory_size      = 256
  timeout          = 120
  environment {
    variables = {
      STATE_TABLE      = aws_dynamodb_table.state[0].name
      ARTIFACTS_BUCKET = aws_s3_bucket.artifacts.id
      AR_ENV           = local.name
      PYTHONIOENCODING = "utf-8"
    }
  }
  depends_on = [aws_cloudwatch_log_group.feedback_export, aws_iam_role_policy.feedback_export]
}

resource "aws_iam_role" "feedback_schedule" {
  count                = local.auth_on ? 1 : 0
  name                 = "${local.name}-feedback-schedule"
  assume_role_policy   = data.aws_iam_policy_document.scheduler_assume.json
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "feedback_schedule" {
  count = local.auth_on ? 1 : 0
  name  = "invoke-the-export"
  role  = aws_iam_role.feedback_schedule[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Sid = "InvokeTheExport", Effect = "Allow", Action = "lambda:InvokeFunction",
    Resource = aws_lambda_function.feedback_export[0].arn }]
  })
}

resource "aws_scheduler_schedule" "feedback_export" {
  count                        = local.auth_on ? 1 : 0
  name                         = "${local.name}-feedback-nightly"
  schedule_expression          = "cron(20 0 * * ? *)" # the day that ended 20 minutes ago
  schedule_expression_timezone = "UTC"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_lambda_function.feedback_export[0].arn
    role_arn = aws_iam_role.feedback_schedule[0].arn
    input    = jsonencode({})
    retry_policy { maximum_retry_attempts = 3 } # a second run writes the same file
  }
}
