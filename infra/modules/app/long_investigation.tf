# Long investigations (ADR-0049): a "why did it change" question that runs as a job, survives a crash
# and waits for an approver.
#
#   the page -- /api/me/long* --> chat service (starts, cancels, decides)
#        | states:StartExecution, states:SendTaskSuccess
#        v
#   state machine  aref-<env>-long     long_investigation.asl.json.tftpl, the file the tests run too
#        | lambda:InvokeFunction, one short call per step, up to long_parallel tests at once
#        v
#   aref-<env>-long    the chat's own package with another handler, like the report Lambda (web.tf)
#        | each step's result, once: the state table; a large one: s3://<artifacts>/reports/long/
#        | past cases: the state table and the index cases-* in S3 Vectors
#        v
#   Bedrock (planner and writer), the warehouse in the package, the forecast store
#
# Why the switch defaults to false. The workload boundary does not yet let a role answer a task token
# or ask the user pool for a person's groups. The owner applies that bootstrap change first
# (docs/runbooks/long_investigations.md), then sets long_investigations_enabled = true. Off, this file
# creates nothing and changes no environment. One rule in artifacts.tf is always there: it deletes old
# files under reports/long/, so nothing is left lying when the switch goes back.
#
# While a job waits for its approver nothing runs: Step Functions holds the token and bills nothing for
# waiting (Standard bills per state transition). Cost when idle: the one alarm reads three
# metrics, $0.30 a month.

variable "long_investigations_enabled" {
  description = "Long investigations (ADR-0049): the state machine, its function, the routes and the page part. false: nothing in long_investigation.tf exists. Needs auth_enabled and the service image: its routes answer there only."
  type        = bool
  default     = false
}

variable "long_wait_days" {
  description = "How long a finished answer waits for an approver. Then it is expired and nobody is asked any more."
  type        = number
  default     = 7
  validation {
    condition     = var.long_wait_days >= 1 && var.long_wait_days <= 30 && floor(var.long_wait_days) == var.long_wait_days
    error_message = "long_wait_days is a whole number from 1 to 30."
  }
}

variable "long_parallel" {
  description = "Tests one job runs at the same time (the Map's MaxConcurrency)."
  type        = number
  default     = 4
  validation {
    condition     = var.long_parallel >= 1 && var.long_parallel <= 4 && floor(var.long_parallel) == var.long_parallel
    error_message = "long_parallel is a whole number from 1 to 4."
  }
}

variable "long_memory_mb" {
  description = "Memory of the step function. The chat's own size runs the same code."
  type        = number
  default     = 1024
  validation {
    condition     = var.long_memory_mb >= 512 && var.long_memory_mb <= 10240 && floor(var.long_memory_mb) == var.long_memory_mb
    error_message = "long_memory_mb is a whole number of MB from 512 to 10240."
  }
}

variable "sales_data_readers" {
  description = "Groups that may read the sales data, checked at every step of a long investigation. [\"all\"]: everybody signed in, as in the chat."
  type        = list(string)
  default     = ["all"]
  validation {
    condition     = length(var.sales_data_readers) > 0 && alltrue([for name in var.sales_data_readers : can(regex("^[A-Za-z0-9_-]{1,64}$", name))])
    error_message = "sales_data_readers names at least one group: letters, digits, - and _."
  }
}

locals {
  # The zip chat function has no such routes: without the service image the page would find nothing.
  long_on       = var.long_investigations_enabled && local.auth_on && local.service_on
  long_name     = "${local.name}-long"
  long_timeout  = 300      # seconds of one step; long.yaml stops the models at 240
  long_running  = 8 * 3600 # seconds a job may run before it waits: long.yaml's 6 hours, and room to finish
  long_files    = "${local.web_prefix}/long/"
  long_cases    = "arn:aws:s3vectors:${local.region}:${local.account_id}:bucket/${local.doc_index_bucket}/index/cases-*"
  long_sfn_arn  = local.long_on ? aws_sfn_state_machine.long[0].arn : ""
  long_pool_arn = local.long_on ? aws_cognito_user_pool.users[0].arn : ""
  long_shared   = local.long_on && (local.graph_on || var.guardrail_enabled)

  # What the API and the steps must agree on. Empty while off: no environment changes.
  long_env = local.long_on ? {
    LONG_INVESTIGATIONS = "1"
    LONG_WAIT_DAYS      = tostring(var.long_wait_days)
    AUTH_USER_POOL_ID   = aws_cognito_user_pool.users[0].id
    SALES_DATA_READERS  = join(",", var.sales_data_readers)
  } : {}
  # Added to the chat functions' environment in api.tf (local.chat_env).
  chat_long_env = local.long_on ? merge(local.long_env, { LONG_STATE_MACHINE_ARN = local.long_sfn_arn }) : {}

  long_routes = local.long_on ? toset([
    "POST /api/me/long",
    "GET /api/me/long",
    "GET /api/me/long/{id}",
    "POST /api/me/long/{id}/cancel",
    "POST /api/me/long/{id}/decision",
    "GET /api/me/cases",
    "GET /api/me/cases/{id}",
    "DELETE /api/me/cases/{id}",
  ]) : toset([])
  # Who a person is and which groups they are in, asked again at every step.
  long_people = { Sid = "AskWhoAPersonIsNow", Effect = "Allow",
    Action = ["cognito-idp:AdminGetUser", "cognito-idp:AdminListGroupsForUser"],
  Resource = [local.long_pool_arn] }
  # Step Functions has no resource for a task token: the token itself, a secret of one waiting step,
  # is what limits this right.
  long_token = { Sid = "AnswerATaskToken", Effect = "Allow", Action = ["states:SendTaskSuccess"], Resource = ["*"] }
}

# --- the function ------------------------------------------------------------------------------

resource "aws_cloudwatch_log_group" "long" {
  count             = local.long_on ? 1 : 0
  name              = "/aws/lambda/${local.long_name}"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "long" {
  count                = local.long_on ? 1 : 0
  name                 = local.long_name
  assume_role_policy   = data.aws_iam_policy_document.lambda_assume.json
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "long" {
  count = local.long_on ? 1 : 0
  name  = "least-privilege"
  role  = aws_iam_role.long[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "ModelsInRegion", Effect = "Allow", Action = ["bedrock:InvokeModel"], # Converse is authorised as InvokeModel
        Resource = distinct(concat(local.writer_model_arns, [for model in [var.planner_model, var.embed_model] :
      "arn:aws:bedrock:${local.region}::foundation-model/${model}"])) },
      # DeleteItem: a job that ends frees the person's lock and drops its task token
      { Sid = "StateTable", Effect = "Allow",
        Action = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Query",
        "dynamodb:DeleteItem"],
      Resource = [aws_dynamodb_table.state[0].arn] },
      { Sid = "BudgetCounter", Effect = "Allow", Action = ["dynamodb:UpdateItem", "dynamodb:GetItem"],
      Resource = [aws_dynamodb_table.budget.arn] },
      { Sid = "LargeResults", Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject"],
      Resource = ["${aws_s3_bucket.artifacts.arn}/${local.long_files}*"] },
      { Sid = "ReadTheForecastStore", Effect = "Allow", Action = ["s3:GetObject"],
      Resource = ["${aws_s3_bucket.artifacts.arn}/${local.forecast_key}"] },
      { Sid = "TellMissingFromDenied", Effect = "Allow", Action = ["s3:ListBucket"], # as in api.tf
      Resource = [aws_s3_bucket.artifacts.arn] },
      { Sid = "SearchDocumentsAndCases", Effect = "Allow", Action = local.doc_index_read,
      Resource = [local.doc_index_arn] },
      # DeleteVectors: a case that expired or was forgotten leaves the index when a search meets it
      { Sid = "KeepAndDropPastCases", Effect = "Allow", Action = ["s3vectors:PutVectors", "s3vectors:DeleteVectors"],
      Resource = [local.long_cases] },
      local.long_people,
      local.long_token,
      { Sid = "Logs", Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"],
      Resource = ["${aws_cloudwatch_log_group.long[0].arn}:*"] },
    ]
  })
}

# The knowledge graph and the managed guardrail, when this environment has them: the chat's own grants.
data "aws_iam_policy_document" "long_shared" {
  source_policy_documents = [data.aws_iam_policy_document.chat_graph.json, data.aws_iam_policy_document.chat_guardrail.json]
}

resource "aws_iam_role_policy" "long_shared" {
  count  = local.long_shared ? 1 : 0
  name   = "graph-and-guardrail"
  role   = aws_iam_role.long[0].id
  policy = data.aws_iam_policy_document.long_shared.json
}

# Same zip as the chat and the report Lambda; another handler. One call is one step of one job.
resource "aws_lambda_function" "long" {
  count            = local.long_on ? 1 : 0
  function_name    = local.long_name
  role             = aws_iam_role.long[0].arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "agentic_reporting.long_investigation.handler.handler"
  filename         = var.chat_lambda_zip
  source_code_hash = filebase64sha256(var.chat_lambda_zip)
  memory_size      = var.long_memory_mb
  timeout          = local.long_timeout
  ephemeral_storage { size = 1024 } # /tmp: the warehouse copy and the forecast store
  environment {
    # No FORECAST_MCP_URL, on purpose: a step reads the store file itself, so it can say which version it read.
    variables = merge({
      DEMO_ENABLED           = tostring(var.api_enabled) # the kill switch stops running jobs too
      LLM_PROVIDER           = "bedrock-converse"
      LLM_MODEL              = var.chat_model
      PLANNER_MODEL          = var.planner_model
      EMBEDDER               = "titan"
      DOC_INDEX_BUCKET       = local.doc_index_bucket
      STATE_TABLE            = aws_dynamodb_table.state[0].name
      BLOB_STORE             = "s3://${aws_s3_bucket.artifacts.id}/${local.web_prefix}"
      BUDGET_TABLE           = aws_dynamodb_table.budget.name
      DAILY_CALL_CAP         = tostring(local.size.public_calls)
      DAILY_USD_CAP          = tostring(local.size.usd_a_day)
      MODEL_READ_TIMEOUT_S   = "25"
      MODEL_ATTEMPTS         = "2"
      DEMO_WORKDIR           = "/tmp/demo"
      ARTIFACTS_BUCKET       = aws_s3_bucket.artifacts.id
      FORECAST_KEY           = local.forecast_key
      FORECAST_CHECK_SECONDS = tostring(var.forecast_check_seconds)
      PYTHONIOENCODING       = "utf-8"
      ANTHROPIC_API_KEY      = ""
      }, local.long_env, local.chat_graph_env, local.chat_guardrail_env, local.observability_env, local.backup_env,
    local.warehouse_app_env)
  }
  depends_on = [aws_cloudwatch_log_group.long, aws_iam_role_policy.long]
}

# --- the state machine -------------------------------------------------------------------------

# No CloudWatch logging for the state machine, for the reasons in ingest.tf: Step Functions keeps each
# execution's history for 90 days, and the function logs every step.

resource "aws_iam_role" "long_sfn" {
  count = local.long_on ? 1 : 0
  name  = "${local.long_name}-sfn"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole",
      Principal = { Service = "states.amazonaws.com" },
    Condition = { StringEquals = { "aws:SourceAccount" = local.account_id } } }]
  })
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "long_sfn" {
  count = local.long_on ? 1 : 0
  name  = "invoke-the-step-function"
  role  = aws_iam_role.long_sfn[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "InvokeTheStepFunction", Effect = "Allow", Action = ["lambda:InvokeFunction"],
      Resource = [aws_lambda_function.long[0].arn] },
    ]
  })
}

resource "aws_sfn_state_machine" "long" {
  count    = local.long_on ? 1 : 0
  name     = local.long_name
  type     = "STANDARD" # it may wait for days, and one name starts one execution
  role_arn = aws_iam_role.long_sfn[0].arn
  definition = templatefile("${path.module}/long_investigation.asl.json.tftpl", {
    function_arn = aws_lambda_function.long[0].arn
    step_seconds = local.long_timeout + 30
    parallel     = var.long_parallel
    wait_seconds = var.long_wait_days * 86400
    job_seconds  = var.long_wait_days * 86400 + local.long_running
  })
  depends_on = [aws_iam_role_policy.long_sfn]
}

# --- what the chat service gains -----------------------------------------------------------------

resource "aws_iam_role_policy" "chat_long" {
  count = local.long_on ? 1 : 0
  name  = "long-investigations"
  role  = aws_iam_role.chat.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "StartALongInvestigation", Effect = "Allow", Action = ["states:StartExecution"],
      Resource = [local.long_sfn_arn] },
      local.long_token,
      local.long_people,
      # PutVectors: when Step Functions does not wake a job, the API does its last steps itself
      { Sid = "KeepAndDropPastCases", Effect = "Allow", Action = ["s3vectors:PutVectors", "s3vectors:DeleteVectors"],
      Resource = [local.long_cases] },
    ]
  })
}

resource "aws_apigatewayv2_route" "long" {
  for_each           = local.long_routes
  api_id             = aws_apigatewayv2_api.api.id
  route_key          = each.value
  target             = "integrations/${aws_apigatewayv2_integration.chat.id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.jwt[0].id
}

# --- the alarm ---------------------------------------------------------------------------------

# A job that failed, ran out of time or was aborted, or an approved one whose past case could not be kept. A job that ended itself (cancelled, no right to the
# data any more, the data changed) or was rejected is a success here: it rings nobody.
resource "aws_cloudwatch_metric_alarm" "long_failed" {
  count               = local.long_on ? 1 : 0
  alarm_name          = "${local.long_name}-failed"
  alarm_description   = "A long investigation failed after its retries, or its past case could not be kept. The runbook docs/runbooks/long_investigations.md says where to look."
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  metric_query {
    id          = "bad"
    expression  = "failed + late + aborted"
    label       = "Long investigations that did not end by themselves"
    return_data = true
  }
  dynamic "metric_query" {
    for_each = { failed = "ExecutionsFailed", late = "ExecutionsTimedOut", aborted = "ExecutionsAborted" }
    content {
      id = metric_query.key
      metric {
        namespace   = "AWS/States"
        metric_name = metric_query.value
        dimensions  = { StateMachineArn = local.long_sfn_arn }
        period      = 300
        stat        = "Sum"
      }
    }
  }
}

# --- outputs (the runbook reads them) --------------------------------------------------------------

output "long_state_machine_arn" {
  value = local.long_on ? local.long_sfn_arn : null
}

output "long_function" {
  value = local.long_on ? aws_lambda_function.long[0].function_name : null
}
