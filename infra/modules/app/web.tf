# The web gate (ADR-0025): state on AWS, the report Lambda, the signed-in routes, and the
# page's sign-in settings. Off when auth_enabled = false.
#
#   chat Lambda (sync, 29 s)  -- /api/me/*, /api/reports* --> state table, checkpoints, S3 pages
#        | lambda:InvokeFunction, InvocationType=Event (async: AWS answers 202 at once)
#        v
#   report Lambda (up to report_timeout_s) --> Bedrock (about 7 calls) --> pause at the gate
#
# Least privilege: each role gets exactly these two tables, the reports/ prefix of the
# artifacts bucket, and (report Lambda only) the writing model and its backup.

locals {
  web_prefix = "reports" # every page the web gate writes: s3://<artifacts>/reports/...
  web_routes = local.auth_on && local.service_on ? toset([
    "POST /api/me/ask",
    "GET /api/me/threads",
    "GET /api/me/threads/{id}",
    "GET /api/me/memory",
    "POST /api/reports/run",
    "GET /api/reports",
    "GET /api/reports/{thread}",
    "POST /api/reports/{thread}/decision",
  ]) : toset([])
  # Added to the chat Lambda's environment in api.tf; an empty map when off (no change at all).
  # AUTH_USERINFO_URL only with Google on: Cognito's userInfo, for a Google user's first name
  # (agentic_reporting/names.py). It needs no IAM right: the user's own token is the key.
  chat_web_env = local.auth_on ? merge({
    STATE_TABLE          = aws_dynamodb_table.state[0].name
    RATE_LIMIT           = "dynamodb://${aws_dynamodb_table.state[0].name}" # questions per minute, one count for all copies
    CHECKPOINT_TABLE     = aws_dynamodb_table.checkpoints[0].name
    BLOB_STORE           = "s3://${aws_s3_bucket.artifacts.id}/${local.web_prefix}"
    REPORT_FUNCTION      = aws_lambda_function.report[0].function_name
    REPORT_FOUR_EYES     = var.four_eyes ? "1" : "0"
    REPORT_RUNS_PER_USER = tostring(var.report_runs_per_user)
    REPORT_RUNS_PER_DAY  = tostring(var.report_runs_per_day)
    CHAT_DAILY_CALLS     = tostring(var.web_daily_calls_per_user)
    CHAT_DAILY_USD       = tostring(var.web_daily_usd_per_user)
    # everybody signed in, together (chat_limits.py): anybody with a Google account can sign in
    # Their dollars are on the one cap everybody shares, DAILY_USD_CAP (api.tf, day_budget.py).
    CHAT_TEAM_DAILY_CALLS = tostring(local.size.signed_in_calls)
    AUTH_ISSUER           = local.auth_issuer
    AUTH_CLIENT_ID        = local.auth_client
  }, local.google_on ? { AUTH_USERINFO_URL = "${local.auth_page_url}/oauth2/userInfo" } : {}) : {}
}

# --- state on AWS ------------------------------------------------------------------------------

# The state store (agentic_reporting/store/dynamodb.py, table_definition): every user's
# threads, memory and limits, and the shared report records. pk = owner, sk = kind#key.
resource "aws_dynamodb_table" "state" {
  count        = local.auth_on ? 1 : 0
  name         = "${local.name}-state"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"
  attribute {
    name = "pk"
    type = "S"
  }
  attribute {
    name = "sk"
    type = "S"
  }
  ttl {
    attribute_name = "expires"
    enabled        = true
  }
  point_in_time_recovery { enabled = true } # restore to any second of the last 35 days
  dynamic "server_side_encryption" {        # full size: our own key (capacity.tf); else the key AWS owns
    for_each = local.full_size ? [1] : []
    content {
      enabled     = true
      kms_key_arn = local.own_key_arn
    }
  }
}

# Paused report runs (agentic_reporting/checkpoint.py, table_definition): LangGraph's
# DynamoDBSaver. The shape is the package's: PK and SK, both strings, and ttl: a run that waits
# 90 days for its approver is deleted (checkpoint.py, KEEP_DAYS).
resource "aws_dynamodb_table" "checkpoints" {
  count        = local.auth_on ? 1 : 0
  name         = "${local.name}-checkpoints"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "PK"
  range_key    = "SK"
  attribute {
    name = "PK"
    type = "S"
  }
  attribute {
    name = "SK"
    type = "S"
  }
  ttl {
    attribute_name = "ttl"
    enabled        = true
  }
  point_in_time_recovery { enabled = true } # restore to any second of the last 35 days
  dynamic "server_side_encryption" {        # full size: our own key (capacity.tf); else the key AWS owns
    for_each = local.full_size ? [1] : []
    content {
      enabled     = true
      kms_key_arn = local.own_key_arn
    }
  }
}

# --- the report Lambda ---------------------------------------------------------------------------

resource "aws_cloudwatch_log_group" "report" {
  count             = local.auth_on ? 1 : 0
  name              = "/aws/lambda/${local.name}-report"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "report" {
  count                = local.auth_on ? 1 : 0
  name                 = "${local.name}-report"
  assume_role_policy   = data.aws_iam_policy_document.lambda_assume.json
  permissions_boundary = local.boundary_arn
}

data "aws_iam_policy_document" "report" {
  count = local.auth_on ? 1 : 0
  statement {
    sid       = "BedrockWriterModelsInRegion"
    actions   = ["bedrock:InvokeModel"] # the Converse API is authorised as InvokeModel
    resources = local.writer_model_arns # the chat model and its backup (backup.tf)
  }
  statement {
    sid       = "BudgetCounter" # the one daily dollar cap (day_budget.py)
    actions   = ["dynamodb:UpdateItem", "dynamodb:GetItem"]
    resources = [aws_dynamodb_table.budget.arn]
  }
  statement {
    sid       = "StateTable"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Query"]
    resources = [aws_dynamodb_table.state[0].arn]
  }
  statement {
    sid = "Checkpoints" # what DynamoDBSaver calls (ADR-0024)
    actions = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:Query", "dynamodb:BatchGetItem",
    "dynamodb:BatchWriteItem"]
    resources = [aws_dynamodb_table.checkpoints[0].arn]
  }
  statement {
    sid       = "ReportPages"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = ["${aws_s3_bucket.artifacts.arn}/${local.web_prefix}/*"]
  }
  statement {
    sid       = "ReadTheForecastStore" # for a report section that reads forecasts
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.artifacts.arn}/${local.forecast_key}"]
  }
  statement {
    sid       = "TellMissingFromDenied" # a missing object is 404, not 403 (see api.tf)
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.artifacts.arn]
  }
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.report[0].arn}:*"]
  }
}

resource "aws_iam_role_policy" "report" {
  count  = local.auth_on ? 1 : 0
  name   = "least-privilege"
  role   = aws_iam_role.report[0].id
  policy = data.aws_iam_policy_document.report[0].json
}

# The Lambda zip (infra/build_chat_lambda.py) with its own handler. Runs one report to the gate, then stops.
resource "aws_lambda_function" "report" {
  count            = local.auth_on ? 1 : 0
  function_name    = "${local.name}-report"
  role             = aws_iam_role.report[0].arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "agentic_reporting.web_api.report_worker"
  filename         = var.chat_lambda_zip
  source_code_hash = filebase64sha256(var.chat_lambda_zip)
  memory_size      = 1024
  timeout          = var.report_timeout_s
  ephemeral_storage { size = 1024 } # /tmp: the warehouse copy and the forecast store
  environment {
    # + local.observability_env (observability.tf: AR_ENV, and tracing and metrics unless off)
    variables = merge({
      DEMO_ENABLED           = tostring(var.api_enabled) # the kill switch stops report runs too
      LLM_PROVIDER           = "bedrock-converse"        # never the fake model in the cloud
      LLM_MODEL              = var.chat_model
      STATE_TABLE            = aws_dynamodb_table.state[0].name
      CHECKPOINT_TABLE       = aws_dynamodb_table.checkpoints[0].name
      BLOB_STORE             = "s3://${aws_s3_bucket.artifacts.id}/${local.web_prefix}"
      REPORT_MAX_LLM_CALLS   = "20"   # a report is about 7 calls; a repair adds a few
      REPORT_MAX_USD         = "0.05" # per run, list-price estimate
      MODEL_READ_TIMEOUT_S   = "45"   # nobody waits here, but one hung call may not use up the run
      MODEL_ATTEMPTS         = "2"
      DEMO_WORKDIR           = "/tmp/demo"
      ARTIFACTS_BUCKET       = aws_s3_bucket.artifacts.id
      FORECAST_KEY           = local.forecast_key
      FORECAST_CHECK_SECONDS = tostring(var.forecast_check_seconds)
      PYTHONIOENCODING       = "utf-8"
      ANTHROPIC_API_KEY      = ""
      BUDGET_TABLE           = aws_dynamodb_table.budget.name
      DAILY_CALL_CAP         = tostring(local.size.public_calls)
      DAILY_USD_CAP          = tostring(local.size.usd_a_day)
    }, local.observability_env, local.backup_env, local.warehouse_app_env)
  }
  depends_on = [aws_cloudwatch_log_group.report, aws_iam_role_policy.report]
}

# An async call that fails (e.g. a timeout) is retried once; the retry continues from the
# last saved step, because every step is checkpointed. Older than an hour: dropped.
resource "aws_lambda_function_event_invoke_config" "report" {
  count                        = local.auth_on ? 1 : 0
  function_name                = aws_lambda_function.report[0].function_name
  maximum_retry_attempts       = 1
  maximum_event_age_in_seconds = 3600
}

# --- what the chat Lambda gains -------------------------------------------------------------------

# Written with jsonencode, not a policy-document data source: a data source that names the report
# Lambda is read only at apply whenever that Lambda has new code, so every code deploy showed this
# policy as "changed" (known after apply) with nothing in it changed. jsonencode is known at plan.
resource "aws_iam_role_policy" "chat_web" {
  count = local.auth_on ? 1 : 0
  name  = "web-gate"
  role  = aws_iam_role.chat.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      # DeleteItem: "forget ..." deletes a user's own items; UpdateItem also counts the rate limit
      { Sid = "StateTable", Effect = "Allow",
        Action = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Query",
        "dynamodb:DeleteItem"],
      Resource = aws_dynamodb_table.state[0].arn },
      # a decision resumes the paused run
      { Sid = "Checkpoints", Effect = "Allow",
        Action = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:Query", "dynamodb:BatchGetItem",
        "dynamodb:BatchWriteItem"],
      Resource = aws_dynamodb_table.checkpoints[0].arn },
      # read previews; publish the approved report
      { Sid = "ReportPages", Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject"],
      Resource = "${aws_s3_bucket.artifacts.arn}/${local.web_prefix}/*" },
      { Sid = "StartAReportRun", Effect = "Allow", Action = "lambda:InvokeFunction",
      Resource = aws_lambda_function.report[0].arn },
    ]
  })
}

# --- the signed-in routes ---------------------------------------------------------------------------

# Same integration as /api/ask; the authorizer runs first, so Lambda only ever sees requests
# with a valid token. POST /api/ask and GET /api/health stay public (api.tf, unchanged).
resource "aws_apigatewayv2_route" "web" {
  for_each           = local.web_routes
  api_id             = aws_apigatewayv2_api.api.id
  route_key          = each.value
  target             = "integrations/${aws_apigatewayv2_integration.chat[0].id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.jwt[0].id
}

# --- the page's sign-in settings ---------------------------------------------------------------------

# Read by web.js at load. Public values only: a public client has no secret. "no-cache" makes
# CloudFront ask S3 each time, so a new apply is seen at once. "google": true only when Google
# sign-in is on (the page then shows "Continue with Google"); off, the file is as before.
resource "aws_s3_object" "site_config" {
  bucket        = aws_s3_bucket.site.id
  key           = "config.json"
  content_type  = "application/json"
  cache_control = "no-cache"
  # "long_investigations": true only when they are on; the page then shows their screen (ADR-0049).
  content = jsonencode(merge({
    env = reverse(split("-", var.name))[0] # "dev" or "prod": the page shows it
    auth = local.auth_on ? merge({
      domain    = local.auth_page_url
      client_id = local.auth_client
      scope     = join(" ", local.auth_scopes)
    }, local.google_on ? { google = true } : {}) : null
  }, local.long_on ? { long_investigations = true } : {}))
}
