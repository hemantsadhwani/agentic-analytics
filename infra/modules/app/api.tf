# The chat API: API Gateway HTTP API (throttled) -> the agent service function (service.tf).
# Least privilege: the function may invoke the chat model, its backup and the embedding model, update one
# DynamoDB table and read the forecast store from the artifacts bucket. Its log right is in service.tf.

resource "random_password" "origin" {
  length  = 40
  special = false
}

resource "aws_dynamodb_table" "budget" {
  name         = "${local.name}-budget"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "day"
  attribute {
    name = "day"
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

data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "chat" {
  name                 = "${local.name}-chat"
  assume_role_policy   = data.aws_iam_policy_document.lambda_assume.json
  permissions_boundary = local.boundary_arn
}

data "aws_iam_policy_document" "chat" {
  source_policy_documents = [
    data.aws_iam_policy_document.chat_graph.json,       # graph.tf: empty without a graph
    data.aws_iam_policy_document.chat_reader.json,      # reader.tf: empty with the reader off
    data.aws_iam_policy_document.chat_investigate.json, # investigate.tf: empty when the model is already granted
    data.aws_iam_policy_document.chat_guardrail.json,   # guardrail.tf: empty with the guardrail off
  ]
  statement {
    sid     = "BedrockModelsInRegion"
    actions = ["bedrock:InvokeModel"] # the Converse API is authorised as InvokeModel
    # the chat model, its backup (backup.tf) and the embedding model
    resources = concat(local.writer_model_arns, ["arn:aws:bedrock:${local.region}::foundation-model/${var.embed_model}"])
  }
  statement {
    sid       = "BudgetCounter"
    actions   = ["dynamodb:UpdateItem", "dynamodb:GetItem"]
    resources = [aws_dynamodb_table.budget.arn]
  }
  statement {
    sid       = "ReadTheForecastStore"
    actions   = ["s3:GetObject"] # GET and HEAD of the one store object
    resources = ["${aws_s3_bucket.artifacts.arn}/${local.forecast_key}"]
  }
  statement {
    # Without it, S3 answers a missing store with 403, not 404, and "no store yet" would
    # look like a permission error in the logs. It lists key names only, never contents.
    sid       = "TellMissingFromDenied"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.artifacts.arn]
  }
}

resource "aws_iam_role_policy" "chat" {
  name   = "least-privilege"
  role   = aws_iam_role.chat.id
  policy = data.aws_iam_policy_document.chat.json
}

# The chat environment: the service function (service.tf) and the AG-UI function (agui.tf) get the same.
locals {
  chat_env = merge({
    DEMO_ENABLED           = tostring(var.api_enabled) # the kill switch (name kept from demo_api)
    LLM_PROVIDER           = "bedrock-converse"
    LLM_MODEL              = var.chat_model
    EMBEDDER               = "titan"
    DOC_INDEX_BUCKET       = local.doc_index_bucket # doc_index.tf
    BUDGET_TABLE           = aws_dynamodb_table.budget.name
    DAILY_CALL_CAP         = tostring(local.size.public_calls)
    DAILY_USD_CAP          = tostring(local.size.usd_a_day) # everybody together: public, signed in, reports
    MODEL_READ_TIMEOUT_S   = "12"                           # one try of one model call (aws_clients.py): two fit in the 29 s
    MODEL_ATTEMPTS         = "2"
    ORIGIN_SECRET          = random_password.origin.result
    DEMO_WORKDIR           = "/tmp/demo"
    ARTIFACTS_BUCKET       = aws_s3_bucket.artifacts.id
    FORECAST_KEY           = local.forecast_key
    FORECAST_CHECK_SECONDS = tostring(var.forecast_check_seconds)
    PYTHONIOENCODING       = "utf-8"
    ANTHROPIC_API_KEY      = ""
    }, local.chat_mcp_env, local.chat_web_env, local.chat_graph_env, local.chat_reader_env, local.chat_investigate_env,
    local.chat_demand_env, local.observability_env, local.chat_guardrail_env, local.backup_env, local.chat_long_env,
  local.warehouse_app_env)
  # observability.tf always sets AR_ENV, and AR_TRACE_EXPORT / AR_METRICS_NAMESPACE unless off;
  # each empty unless switched on (mcp.tf, web.tf, graph.tf, reader.tf); investigate.tf always
  # sets INVESTIGATE_ENABLED (the kill switch, "1" or "0") and PLANNER_MODEL; demand.tf always
  # sets DEMAND_ENABLED ("0" when the agent does not exist) and, with the agent, where it is
  # and the sales assistant's client id and secret (sensitive); long_investigation.tf: empty unless on
}

resource "aws_apigatewayv2_api" "api" {
  name          = "${local.name}-api"
  protocol_type = "HTTP"
}

# A new environment has no service image on its first apply (service.tf), so it has no /api yet: the
# integration and every route come with the image.
resource "aws_apigatewayv2_integration" "chat" {
  count                  = local.service_on ? 1 : 0
  api_id                 = aws_apigatewayv2_api.api.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.service[0].invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = 29000
  depends_on             = [aws_lambda_permission.service_api] # API Gateway may call it before it is used
}

resource "aws_apigatewayv2_route" "ask" {
  count     = local.service_on ? 1 : 0
  api_id    = aws_apigatewayv2_api.api.id
  route_key = "POST /api/ask"
  target    = "integrations/${aws_apigatewayv2_integration.chat[0].id}"
}

resource "aws_apigatewayv2_route" "health" {
  count     = local.service_on ? 1 : 0
  api_id    = aws_apigatewayv2_api.api.id
  route_key = "GET /api/health"
  target    = "integrations/${aws_apigatewayv2_integration.chat[0].id}"
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.api.id
  name        = "$default"
  auto_deploy = true
  default_route_settings {
    throttling_rate_limit  = local.size.api_rate
    throttling_burst_limit = local.size.api_burst
  }
}
