# The Sales Control Tower (ADR-0053): the state machine that carries a case, and what starts it.
#
#   a run of the sales pipeline ended well --> EventBridge rule --+
#   the page (a replay, or a person's yes) --> chat service ------+--> state machine  aref-<env>-tower
#                                                                        | tower.asl.json.tftpl, the file the tests run too
#                                                                        | one short Lambda call per step
#                                                                        v
#   aref-<env>-tower    the chat's own package with another handler, like aref-<env>-long
#        |--> the state table: cases, the live board, what each step made
#        |--> Bedrock, the documents' index, the knowledge graph: the investigation team
#        |--> the demand agent, over A2A, with the sales assistant's own client
#        +--> the tickets function (tickets.tf): the only way out, after a person's yes
#
# No run waits for a person. The first run ends when the case waits, and a yes starts a second one. So no
# role here may continue a paused run (no states:SendTaskSuccess), and a lost run loses no decision.
#
# Standard bills per state transition, and nothing while no case runs. Cost when idle: the one alarm reads
# three metrics, $0.30 a month.

variable "control_tower_enabled" {
  description = "The Sales Control Tower (ADR-0053): the state machine, its function, the trigger and the alarm. false: only its routes exist, and they say that it is switched off. Needs auth_enabled and the service image. The trigger needs the sales pipeline; without it only the replay button starts a run."
  type        = bool
  default     = false
}

locals {
  # The zip chat function has no such routes: without the service image the page would find nothing.
  tower_served  = local.auth_on && local.service_on
  tower_on      = var.control_tower_enabled && local.tower_served
  tower_name    = "${local.name}-tower"
  tower_timeout = 300      # seconds of one step; the longest one waits three minutes for the demand agent
  tower_running = 2 * 3600 # seconds of one run, with every retry
  # Built from its name, because the function starts runs of the machine that calls it.
  tower_sfn_arn = "arn:aws:states:${local.region}:${local.account_id}:stateMachine:${local.tower_name}"
  # Added to the chat functions' environment in api.tf (local.chat_env). Empty while off.
  tower_env    = local.tower_on ? { TOWER_STATE_MACHINE_ARN = local.tower_sfn_arn } : {}
  tower_shared = local.tower_on && (local.graph_on || var.guardrail_enabled)
  start_tower = { Sid = "StartTheTowersRuns", Effect = "Allow", Action = ["states:StartExecution"],
  Resource = [local.tower_sfn_arn] }

  # No JWT authorizer: a visitor may read and replay. The service checks the token of everybody who sends
  # one, and says which route needs a person or an approver (api/routes/tower.py).
  tower_routes = local.tower_served ? toset([
    "POST /api/tower/replay",
    "POST /api/tower/warmup",
    "GET /api/tower/summary",
    "GET /api/tower/cases",
    "GET /api/tower/cases/{id}",
    "GET /api/tower/cases/{id}/board",
    "POST /api/tower/cases/{id}/decision",
    "POST /api/tower/cases/{id}/dismiss",
    "GET /api/tower/approvals",
    "GET /api/tower/audit",
    "POST /api/tower/tickets/{id}/outcome",
    "GET /api/agents",
    "GET /api/quality",
    "POST /api/feedback",
  ]) : toset([])
}

# --- the function ------------------------------------------------------------------------------

resource "aws_cloudwatch_log_group" "tower" {
  count             = local.tower_on ? 1 : 0
  name              = "/aws/lambda/${local.tower_name}"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "tower" {
  count                = local.tower_on ? 1 : 0
  name                 = local.tower_name
  assume_role_policy   = data.aws_iam_policy_document.lambda_assume.json
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "tower" {
  count = local.tower_on ? 1 : 0
  name  = "least-privilege"
  role  = aws_iam_role.tower[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "ModelsInRegion", Effect = "Allow", Action = ["bedrock:InvokeModel"], # Converse is authorised as InvokeModel
        Resource = distinct(concat(local.writer_model_arns, [for model in [var.planner_model, var.embed_model] :
      "arn:aws:bedrock:${local.region}::foundation-model/${model}"])) },
      { Sid    = "StateTable", Effect = "Allow",
        Action = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Query"],
      Resource = [aws_dynamodb_table.state[0].arn] },
      { Sid = "BudgetCounter", Effect = "Allow", Action = ["dynamodb:UpdateItem", "dynamodb:GetItem"],
      Resource = [aws_dynamodb_table.budget.arn] },
      # A case's id starts with "C-": the files of a person's long investigation stay out of reach.
      { Sid = "LargeResults", Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject"],
      Resource = ["${aws_s3_bucket.artifacts.arn}/${local.long_files}C-*"] },
      { Sid = "ReadTheForecastStore", Effect = "Allow", Action = ["s3:GetObject"],
      Resource = ["${aws_s3_bucket.artifacts.arn}/${local.forecast_key}"] },
      { Sid = "TellMissingFromDenied", Effect = "Allow", Action = ["s3:ListBucket"], # as in api.tf
      Resource = [aws_s3_bucket.artifacts.arn] },
      { Sid = "SearchDocuments", Effect = "Allow", Action = local.doc_index_read, Resource = [local.doc_index_arn] },
      local.start_tower, # the look at a month starts one run for each case
      { Sid = "Logs", Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"],
      Resource = ["${aws_cloudwatch_log_group.tower[0].arn}:*"] },
    ]
  })
}

# The knowledge graph and the managed guardrail, when this environment has them: the chat's own grants.
data "aws_iam_policy_document" "tower_shared" {
  source_policy_documents = [data.aws_iam_policy_document.chat_graph.json, data.aws_iam_policy_document.chat_guardrail.json]
}

resource "aws_iam_role_policy" "tower_shared" {
  count  = local.tower_shared ? 1 : 0
  name   = "graph-and-guardrail"
  role   = aws_iam_role.tower[0].id
  policy = data.aws_iam_policy_document.tower_shared.json
}

# The client secret for the demand agent, where it lives in Secrets Manager (secrets.tf).
resource "aws_iam_role_policy" "tower_secret" {
  count = local.tower_on && local.secret_on ? 1 : 0
  name  = "sales-assistant-secret"
  role  = aws_iam_role.tower[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Sid = "ReadOneSecret", Effect = "Allow", Action = ["secretsmanager:GetSecretValue"],
    Resource = [aws_secretsmanager_secret.sales_assistant[0].arn] }]
  })
}

# Same zip as the chat and the long investigations; another handler. One call is one step of one case.
resource "aws_lambda_function" "tower" {
  count            = local.tower_on ? 1 : 0
  function_name    = local.tower_name
  role             = aws_iam_role.tower[0].arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "agentic_reporting.workflows.tower.handler.handler"
  filename         = var.chat_lambda_zip
  source_code_hash = filebase64sha256(var.chat_lambda_zip)
  memory_size      = 1024
  timeout          = local.tower_timeout
  ephemeral_storage { size = 1024 } # /tmp: the warehouse copy and the forecast store
  environment {
    # No FORECAST_MCP_URL, on purpose: the watcher reads the store file itself, as the long steps do.
    variables = merge({
      DEMO_ENABLED           = tostring(var.api_enabled) # the kill switch stops new cases too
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
      }, local.tower_env, local.chat_demand_env, local.chat_graph_env, local.chat_guardrail_env,
    local.observability_env, local.backup_env, local.warehouse_app_env, local.tickets_env)
  }
  depends_on = [aws_cloudwatch_log_group.tower, aws_iam_role_policy.tower]
}

# The right to call the tickets function (tickets.tf). This role is also the only one named in
# local.tickets_writer_roles, so it alone may open a ticket there.
resource "aws_iam_role_policy" "tower_tickets" {
  count  = local.tower_on && local.tickets_on ? 1 : 0
  name   = "call-the-tickets-function"
  role   = aws_iam_role.tower[0].id
  policy = data.aws_iam_policy_document.call_tickets[0].json
}

# --- the state machine -------------------------------------------------------------------------

# No CloudWatch logging for the state machine, for the reasons in ingest.tf: Step Functions keeps each
# execution's history for 90 days, and the function logs every step.

resource "aws_iam_role" "tower_sfn" {
  count = local.tower_on ? 1 : 0
  name  = "${local.tower_name}-sfn"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole",
      Principal = { Service = "states.amazonaws.com" },
    Condition = { StringEquals = { "aws:SourceAccount" = local.account_id } } }]
  })
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "tower_sfn" {
  count = local.tower_on ? 1 : 0
  name  = "invoke-the-tower-function"
  role  = aws_iam_role.tower_sfn[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Sid = "InvokeTheTowerFunction", Effect = "Allow", Action = ["lambda:InvokeFunction"],
    Resource = [aws_lambda_function.tower[0].arn] }]
  })
}

resource "aws_sfn_state_machine" "tower" {
  count    = local.tower_on ? 1 : 0
  name     = local.tower_name
  type     = "STANDARD" # one name starts one run, so a repeated start starts nothing
  role_arn = aws_iam_role.tower_sfn[0].arn
  definition = templatefile("${path.module}/tower.asl.json.tftpl", {
    function_arn = aws_lambda_function.tower[0].arn
    step_seconds = local.tower_timeout + 30
    run_seconds  = local.tower_running
    retry        = file("${path.module}/tower_retry.json")
  })
  depends_on = [aws_iam_role_policy.tower_sfn]
}

# --- new sales data starts a look ----------------------------------------------------------------

# The sales pipeline is not changed: AWS itself says when one of its runs succeeded.
resource "aws_cloudwatch_event_rule" "tower" {
  count       = local.tower_on && local.sales_on ? 1 : 0
  name        = "${local.tower_name}-new-sales"
  description = "A run of the sales pipeline that ended well starts the control tower's look at the newest closed month."
  event_pattern = jsonencode({
    source        = ["aws.states"]
    "detail-type" = ["Step Functions Execution Status Change"]
    detail        = { status = ["SUCCEEDED"], stateMachineArn = [local.sales_sfn_arn] }
  })
}

resource "aws_iam_role" "tower_events" {
  count = local.tower_on && local.sales_on ? 1 : 0
  name  = "${local.tower_name}-events"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole",
      Principal = { Service = "events.amazonaws.com" },
    Condition = { StringEquals = { "aws:SourceAccount" = local.account_id } } }]
  })
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "tower_events" {
  count  = local.tower_on && local.sales_on ? 1 : 0
  name   = "start-the-tower-state-machine"
  role   = aws_iam_role.tower_events[0].id
  policy = jsonencode({ Version = "2012-10-17", Statement = [local.start_tower] })
}

resource "aws_cloudwatch_event_target" "tower" {
  count     = local.tower_on && local.sales_on ? 1 : 0
  rule      = aws_cloudwatch_event_rule.tower[0].name
  target_id = "tower-state-machine"
  arn       = aws_sfn_state_machine.tower[0].arn
  role_arn  = aws_iam_role.tower_events[0].arn
  input     = jsonencode({ go = "watch", month = "", run = "", owner = "org" }) # a live look: runs.py, Watch
}

# --- what the chat service gains -----------------------------------------------------------------

resource "aws_iam_role_policy" "chat_tower" {
  count  = local.tower_on ? 1 : 0
  name   = "control-tower"
  role   = aws_iam_role.chat.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [local.start_tower] })
}

resource "aws_apigatewayv2_route" "tower" {
  for_each           = local.tower_routes
  api_id             = aws_apigatewayv2_api.api.id
  route_key          = each.value
  target             = "integrations/${aws_apigatewayv2_integration.chat.id}"
  authorization_type = "NONE" # the service checks the token itself
}

# --- the alarm ---------------------------------------------------------------------------------

# A run that failed after its retries, ran out of time or was aborted. A case that ends early (no ticket fits,
# a rule refused it, the day's cap is used up) is a success here: it rings nobody.
resource "aws_cloudwatch_metric_alarm" "tower_failed" {
  count               = local.tower_on ? 1 : 0
  alarm_name          = "${local.tower_name}-failed"
  alarm_description   = "A run of the control tower failed after its retries. The runbook docs/runbooks/control_tower.md says where to look."
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  metric_query {
    id          = "bad"
    expression  = "failed + late + aborted"
    label       = "Runs of the control tower that did not end by themselves"
    return_data = true
  }
  dynamic "metric_query" {
    for_each = { failed = "ExecutionsFailed", late = "ExecutionsTimedOut", aborted = "ExecutionsAborted" }
    content {
      id = metric_query.key
      metric {
        namespace   = "AWS/States"
        metric_name = metric_query.value
        dimensions  = { StateMachineArn = local.tower_sfn_arn }
        period      = 300
        stat        = "Sum"
      }
    }
  }
}

# --- outputs (the runbook reads them) --------------------------------------------------------------

output "tower_state_machine_arn" {
  value = local.tower_on ? local.tower_sfn_arn : null
}

output "tower_function" {
  value = local.tower_on ? aws_lambda_function.tower[0].function_name : null
}
