# The AG-UI stream (ADR-0031): POST /api/agui and POST /api/me/agui, live, step by step.
#
#   browser --> CloudFront --+-- /api/agui, /api/me/agui --> Lambda function URL (RESPONSE_STREAM)
#                            |                                --> aref-<env>-agui (the service image,
#                            |                                    adapter in response_stream mode)
#                            +-- every other /api/* -------> API Gateway --> aref-<env>-service
#
# Why a second function: API Gateway's HTTP API buffers a Lambda reply and stops at 30 s, so the
# steps would arrive in one piece at the end. A function URL in RESPONSE_STREAM mode sends each
# chunk as uvicorn writes it. The Lambda Web Adapter's invoke mode (AWS_LWA_INVOKE_MODE) is one
# setting per function: "buffered" answers API Gateway's integration, "response_stream" writes
# Lambda's streaming response format, which API Gateway's (buffered) integration cannot read.
# So one function cannot serve both, and this one serves only the two AG-UI routes.
#
# The same image digest, role, environment, memory and storage as the service function
# (service.tf): both answer identically; only the adapter's mode, the timeout and the
# concurrency cap differ. It exists only when the service function does (local.service_on).
#
# Who may call it. The URL's AuthType is NONE, and that is safe here for the same reason the
# API Gateway origin is: the service refuses every /api/ request without CloudFront's secret
# header (x-origin-verify, service/middleware.py Guard, 403), so the bare URL answers nothing. The signed-in
# route checks the Cognito token in the service itself (tokens.py), on every runtime.
# Not AWS_IAM with an origin access control: CloudFront would sign each request with SigV4 in
# the Authorization header, where the page sends its Cognito token, and for a POST the page
# would also have to send the body's SHA-256 (x-amz-content-sha256), since Lambda does not
# accept an unsigned payload. Both would change the page's contract for no gain over the secret.
#
# Cost and abuse caps: no provisioned concurrency (scales to zero, nothing billed idle); a
# reserved concurrency cap (var.agui_concurrency); and the service's own daily budget and
# per-minute limit, read from the same tables through the same environment (BUDGET_TABLE,
# DAILY_CALL_CAP, DAILY_USD_CAP, RATE_LIMIT). API Gateway's throttle does not apply to this path.

# Why CloudFront takes the URL's host from a variable, not from the resource: the function's
# environment holds the sign-in app client id (AUTH_CLIENT_ID), the app client's callback is the
# distribution's address, and the distribution would name this function's URL: a cycle Terraform
# refuses. So the stack outputs the host (agui_url_host) and the deploy passes it back in as
# var.agui_origin_host: the run that first makes the URL applies, reads the output, then plans
# again (guarded) and adds the two CloudFront behaviours; every later run knows it at the start.
locals {
  agui_on = local.service_on
  # a stream may run longer than /api, and an investigation's planner writes a longer reply
  agui_env = merge(local.chat_env, { AWS_LWA_INVOKE_MODE = "response_stream", MODEL_READ_TIMEOUT_S = "25" })
  # https://<url-id>.lambda-url.<region>.on.aws/ -> the host CloudFront connects to
  agui_url_host = local.agui_on ? trimsuffix(trimprefix(aws_lambda_function_url.agui[0].function_url, "https://"), "/") : ""
  # The two behaviours exist only when the function exists AND the deploy passed its host in.
  agui_routed = local.agui_on && var.agui_origin_host != ""
  agui_paths  = local.agui_routed ? ["/api/agui", "/api/me/agui"] : []
}

resource "aws_cloudwatch_log_group" "agui" {
  count             = local.agui_on ? 1 : 0
  name              = "/aws/lambda/${local.name}-agui"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role_policy" "agui_logs" {
  count = local.agui_on ? 1 : 0
  name  = "agui-logs"
  role  = aws_iam_role.chat.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Sid = "Logs", Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"],
    Resource = "${aws_cloudwatch_log_group.agui[0].arn}:*" }]
  })
}

resource "aws_lambda_function" "agui" {
  count                          = local.agui_on ? 1 : 0
  function_name                  = "${local.name}-agui"
  role                           = aws_iam_role.chat.arn # the service's role: the same rights, no more
  package_type                   = "Image"
  image_uri                      = local.service_image # the same digest as aref-<env>-service
  architectures                  = ["arm64"]
  memory_size                    = var.chat_memory_mb
  timeout                        = var.agui_timeout_s
  reserved_concurrent_executions = local.size.streams # a cap, not provisioned: scales to zero
  ephemeral_storage { size = 1024 }                   # /tmp: the warehouse copy, the index, the forecast store
  environment {
    variables = local.agui_env
  }
  depends_on = [aws_cloudwatch_log_group.agui, aws_iam_role_policy.agui_logs, aws_iam_role_policy.chat,
  aws_iam_role_policy.chat_docs_index, aws_ecr_repository_policy.service, aws_iam_role_policy.service_pull_shared]
}

resource "aws_lambda_function_url" "agui" {
  count              = local.agui_on ? 1 : 0
  function_name      = aws_lambda_function.agui[0].function_name
  authorization_type = "NONE"            # see the header: the service checks CloudFront's secret
  invoke_mode        = "RESPONSE_STREAM" # chunks reach CloudFront as uvicorn writes them
}

# A NONE function URL needs a resource policy that lets anyone call the URL. Since October 2025 a
# new function URL also needs lambda:InvokeFunction, limited to URL calls by the condition
# lambda:InvokedViaFunctionUrl (Lambda docs, "Control access to Lambda function URLs"). The
# pinned provider (5.100.0) cannot set that condition, and the same statement without it would
# let any AWS account invoke the function directly. So the deploy adds that one statement with
# infra/function_url_access.py (idempotent, checked in the smoke test), right after the apply.
resource "aws_lambda_permission" "agui_url" {
  count                  = local.agui_on ? 1 : 0
  statement_id           = "FunctionURLAllowPublicAccess"
  action                 = "lambda:InvokeFunctionUrl"
  function_name          = aws_lambda_function.agui[0].function_name
  principal              = "*"
  function_url_auth_type = "NONE"
}
