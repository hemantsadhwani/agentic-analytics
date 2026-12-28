# The same agent as dev runs it: a front door and a worker, two Lambda functions. The same image as on
# AgentCore, started the Lambda way.
locals {
  functions = {
    front  = { command = "demand_agent.lambda_front.handler", memory = 1024, timeout = 30 }
    worker = { command = "demand_agent.worker.handler", memory = 3008, timeout = 600 }
  }
}

resource "aws_cloudwatch_log_group" "lambda" {
  for_each          = local.functions
  name              = "/aws/lambda/${local.name}-${each.key}"
  retention_in_days = 7
}

resource "aws_iam_role" "lambda" {
  name = "${local.name}-lambda"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "lambda" {
  name = "least-privilege"
  role = aws_iam_role.lambda.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(local.review_rights["lambda"], [
      { Sid = "StartTheWorker", Effect = "Allow", Action = ["lambda:InvokeFunction"],
      Resource = ["arn:aws:lambda:${local.region}:${local.account_id}:function:${local.name}-worker"] },
      { Sid = "Logs", Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"],
      Resource = [for group in aws_cloudwatch_log_group.lambda : "${group.arn}:*"] },
    ])
  })
}

resource "aws_lambda_function" "agent" {
  for_each      = local.on == 1 ? local.functions : {}
  function_name = "${local.name}-${each.key}"
  role          = aws_iam_role.lambda.arn
  package_type  = "Image"
  image_uri     = local.image
  architectures = ["arm64"]
  image_config {
    entry_point = ["/lambda-entrypoint.sh"]
    command     = [each.value.command]
  }
  memory_size = each.value.memory
  timeout     = each.value.timeout
  ephemeral_storage { size = 1024 }
  environment {
    variables = merge(local.agent_env["lambda"], { DEMAND_WORKER_FUNCTION = "${local.name}-worker" })
  }
  depends_on = [aws_cloudwatch_log_group.lambda, aws_iam_role_policy.lambda, aws_ecr_repository_policy.lambda_may_pull]
}

resource "aws_lambda_function_event_invoke_config" "worker" {
  count                  = local.on
  function_name          = aws_lambda_function.agent["worker"].function_name
  maximum_retry_attempts = 0
}

# Open to the internet like dev's: the card is public, and the door checks the tokens on every other call.
resource "aws_lambda_function_url" "front" {
  count              = local.on
  function_name      = aws_lambda_function.agent["front"].function_name
  authorization_type = "NONE"
}

resource "aws_lambda_permission" "url" {
  count                  = local.on
  statement_id           = "FunctionURLAllowPublicAccess"
  action                 = "lambda:InvokeFunctionUrl"
  function_name          = aws_lambda_function.agent["front"].function_name
  principal              = "*"
  function_url_auth_type = "NONE"
}

resource "aws_lambda_permission" "through_the_url_only" {
  count                    = local.on
  statement_id             = "InvokeOnlyThroughTheURL"
  action                   = "lambda:InvokeFunction"
  function_name            = aws_lambda_function.agent["front"].function_name
  principal                = "*"
  invoked_via_function_url = true
}
