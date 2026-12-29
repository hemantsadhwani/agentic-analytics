# Optional (var.mcp_lambda_enabled): the forecast MCP server as its own Lambda behind a function
# URL with IAM auth (forecasting/mcp_lambda.py, ADR-0023). The Lambda zip (infra/build_chat_lambda.py) with its own handler.
# When on, the chat Lambda calls the forecast tools over HTTP, signed with its own role,
# instead of in-process (FORECAST_MCP_URL + FORECAST_MCP_AUTH=iam, merged into its environment).

locals {
  mcp_on = var.mcp_lambda_enabled
  # Added to the chat Lambda's environment in api.tf; an empty map when off (no change at all).
  chat_mcp_env = local.mcp_on ? {
    FORECAST_MCP_URL  = "${aws_lambda_function_url.mcp[0].function_url}mcp" # the URL ends in "/"
    FORECAST_MCP_AUTH = "iam"
  } : {}
}

resource "aws_cloudwatch_log_group" "mcp" {
  count             = local.mcp_on ? 1 : 0
  name              = "/aws/lambda/${local.name}-mcp"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "mcp" {
  count                = local.mcp_on ? 1 : 0
  name                 = "${local.name}-mcp"
  assume_role_policy   = data.aws_iam_policy_document.lambda_assume.json
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "mcp" {
  count = local.mcp_on ? 1 : 0
  name  = "least-privilege"
  role  = aws_iam_role.mcp[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "ReadTheForecastStore", Effect = "Allow", Action = "s3:GetObject",
      Resource = "${aws_s3_bucket.artifacts.arn}/${local.forecast_key}" },
      { Sid = "TellMissingFromDenied", Effect = "Allow", Action = "s3:ListBucket",
      Resource = aws_s3_bucket.artifacts.arn },
      { Sid = "Logs", Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"],
      Resource = "${aws_cloudwatch_log_group.mcp[0].arn}:*" },
    ]
  })
}

resource "aws_lambda_function" "mcp" {
  count            = local.mcp_on ? 1 : 0
  function_name    = "${local.name}-mcp"
  role             = aws_iam_role.mcp[0].arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "forecasting.mcp_lambda.handler"
  filename         = var.chat_lambda_zip
  source_code_hash = filebase64sha256(var.chat_lambda_zip)
  memory_size      = 512
  timeout          = 30
  environment {
    variables = merge({
      ARTIFACTS_BUCKET       = aws_s3_bucket.artifacts.id
      FORECAST_KEY           = local.forecast_key
      FORECAST_CHECK_SECONDS = tostring(var.forecast_check_seconds)
      PYTHONIOENCODING       = "utf-8"
    }, local.warehouse_reader_env)
  }
  depends_on = [aws_cloudwatch_log_group.mcp, aws_iam_role_policy.mcp]
}

resource "aws_lambda_function_url" "mcp" {
  count              = local.mcp_on ? 1 : 0
  function_name      = aws_lambda_function.mcp[0].function_name
  authorization_type = "AWS_IAM" # AWS checks the SigV4 signature before the function runs
}

# The chat role may call this one function URL, signed. Two actions: AWS checks both for a
# function URL call; the URL action is limited to the IAM-auth URL.
resource "aws_iam_role_policy" "chat_mcp" {
  count = local.mcp_on ? 1 : 0
  name  = "call-the-mcp-lambda"
  role  = aws_iam_role.chat.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid      = "InvokeTheMcpUrl", Effect = "Allow", Action = "lambda:InvokeFunctionUrl",
        Resource = aws_lambda_function.mcp[0].arn,
      Condition = { StringEquals = { "lambda:FunctionUrlAuthType" = "AWS_IAM" } } },
      { Sid = "InvokeTheMcpFunction", Effect = "Allow", Action = "lambda:InvokeFunction",
      Resource = aws_lambda_function.mcp[0].arn },
    ]
  })
}
