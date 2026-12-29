# Observability (ADR-0037): the environment that turns tracing and the answer metrics on, and
# the alarms on every entry point. All alarms notify the one topic in alarms.tf.
#
#   functions that answer people ── spans: JSON lines on stdout (AR_TRACE_EXPORT=log), so they
#   (chat, service, agui, report,     land in each function's own log group: no new permission
#    demand front door and worker) ── metrics: CloudWatch Embedded Metric Format lines, namespace
#                                     AR_METRICS_NAMESPACE, one dimension Environment = AR_ENV;
#                                     CloudWatch turns the log lines into metrics (no PutMetricData)
#
#   alarms (5 minutes, threshold 1, missing data = not breaching: no traffic is not an error)
#     chat-errors (alarms.tf)  the function behind /api + the HTTP API's 5xx
#     stream-errors            the AG-UI stream function + its function URL's 5xx
#     demand-errors            the demand agent's front door + its function URL's 5xx
#     demand-worker-errors     the demand worker
#     report-failures          the report function, and runs it ended as failed (ReportFailures)
#     budget-near-cap          answers in the last 24 h >= 80% of daily_call_cap
#     model-backups            the backup model answered for the chat model (backup.tf)
#     guardrail-skipped        a Bedrock guardrail check failed and was skipped (backup.tf)
#
# Not here, on purpose: dashboards, X-Ray and Application Signals (the deploy role may not create
# them). The pipeline and MCP functions get no observability environment: they answer no person.
# Cost: an alarm bills about $0.10 a month per metric it reads, whatever the traffic.

locals {
  # Merged into the chat environment (api.tf: the zip chat, service and AG-UI functions), the
  # report function (web.tf) and the demand front door and worker (demand.tf). The values come
  # from var.name, var.release, var.trace_export and var.metrics_namespace (variables_observability.tf).
  observability_env = merge(
    { AR_ENV = local.name },
    var.release != "" ? { AR_RELEASE = var.release } : {},
    var.trace_export != "off" ? { AR_TRACE_EXPORT = var.trace_export } : {},
    var.metrics_namespace != "" ? { AR_METRICS_NAMESPACE = var.metrics_namespace } : {},
  )

  # What chat_errors (alarms.tf) reads once the service function serves /api (ADR-0029). Empty
  # while the zip chat function still does: the alarm then watches that function alone.
  api_error_metrics = local.service_on ? [
    { id = "fn_errors", namespace = "AWS/Lambda", metric = "Errors",
    dimensions = tomap({ FunctionName = aws_lambda_function.service[0].function_name }) },
    { id = "api_5xx", namespace = "AWS/ApiGateway", metric = "5xx",
    dimensions = tomap({ ApiId = aws_apigatewayv2_api.api.id }) },
  ] : []
}

# The AG-UI stream (agui.tf): a function error, or a 5xx its function URL returned (a timeout,
# a throttle, a crash before the first byte). Metric math treats a missing point as 0.
resource "aws_cloudwatch_metric_alarm" "stream_errors" {
  count               = local.agui_on ? 1 : 0
  alarm_name          = "${local.name}-stream-errors"
  alarm_description   = "The AG-UI stream function ${aws_lambda_function.agui[0].function_name} failed, or its function URL answered 5xx, at least once in 5 minutes."
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]

  metric_query {
    id = "fn_errors"
    metric {
      namespace   = "AWS/Lambda"
      metric_name = "Errors"
      dimensions  = { FunctionName = aws_lambda_function.agui[0].function_name }
      period      = 300
      stat        = "Sum"
    }
  }
  metric_query {
    id = "url_5xx"
    metric {
      namespace   = "AWS/Lambda"
      metric_name = "Url5xxCount"
      dimensions  = { FunctionName = aws_lambda_function.agui[0].function_name }
      period      = 300
      stat        = "Sum"
    }
  }
  metric_query {
    id          = "failures"
    expression  = "fn_errors + url_5xx"
    label       = "Stream function errors + URL 5xx"
    return_data = true
  }
}

# The demand agent's front door (demand.tf): the same two signals as the stream.
resource "aws_cloudwatch_metric_alarm" "demand_errors" {
  count               = local.demand_on ? 1 : 0
  alarm_name          = "${local.name}-demand-errors"
  alarm_description   = "The demand agent's front door ${aws_lambda_function.demand[0].function_name} failed, or its function URL answered 5xx, at least once in 5 minutes."
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]

  metric_query {
    id = "fn_errors"
    metric {
      namespace   = "AWS/Lambda"
      metric_name = "Errors"
      dimensions  = { FunctionName = aws_lambda_function.demand[0].function_name }
      period      = 300
      stat        = "Sum"
    }
  }
  metric_query {
    id = "url_5xx"
    metric {
      namespace   = "AWS/Lambda"
      metric_name = "Url5xxCount"
      dimensions  = { FunctionName = aws_lambda_function.demand[0].function_name }
      period      = 300
      stat        = "Sum"
    }
  }
  metric_query {
    id          = "failures"
    expression  = "fn_errors + url_5xx"
    label       = "Front door errors + URL 5xx"
    return_data = true
  }
}

# The worker is started asynchronously (no URL): a Lambda error is its only failure signal. A
# review the worker itself marks failed is not an error here; the task table holds that.
resource "aws_cloudwatch_metric_alarm" "demand_worker_errors" {
  count               = local.demand_on ? 1 : 0
  alarm_name          = "${local.name}-demand-worker-errors"
  alarm_description   = "The demand worker ${aws_lambda_function.demand_worker[0].function_name} failed (an exception or a timeout) at least once in 5 minutes. AWS does not retry it: read its log."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.demand_worker[0].function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}

# The report function catches its own errors, writes "failed" on the run's row and ends normally, so
# its Lambda Errors show only a timeout or a crash. The code counts the runs that did not reach the
# gate (metrics.count); the alarm adds the two. Without a metrics namespace: Lambda errors only.
resource "aws_cloudwatch_metric_alarm" "report_failures" {
  count               = local.auth_on ? 1 : 0
  alarm_name          = "${local.name}-report-failures"
  alarm_description   = "A report run of ${aws_lambda_function.report[0].function_name} failed, or the function timed out, at least once in 5 minutes. The run's row and the function's log say why."
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]

  metric_query {
    id = "fn_errors"
    metric {
      namespace   = "AWS/Lambda"
      metric_name = "Errors"
      dimensions  = { FunctionName = aws_lambda_function.report[0].function_name }
      period      = 300
      stat        = "Sum"
    }
  }
  dynamic "metric_query" {
    for_each = var.metrics_namespace != "" ? ["runs"] : []
    content {
      id = metric_query.value
      metric {
        namespace   = var.metrics_namespace
        metric_name = "ReportFailures"
        dimensions  = { Environment = local.name } # the same value as AR_ENV
        period      = 300
        stat        = "Sum"
      }
    }
  }
  metric_query {
    id          = "failures"
    expression  = var.metrics_namespace != "" ? "fn_errors + runs" : "fn_errors + 0"
    label       = "Report function errors + failed runs"
    return_data = true
  }
}

# The daily question cap (DAILY_CALL_CAP) is near. The code counts the cap per UTC day; this
# alarm sums the Answers metric over the last 24 hours, so it is an early warning, not the cap.
# One mail when it fires (no OK action: it clears on its own as the day rolls on).
resource "aws_cloudwatch_metric_alarm" "budget_near_cap" {
  count               = var.metrics_namespace != "" ? 1 : 0
  alarm_name          = "${local.name}-budget-near-cap"
  alarm_description   = "Answers in the last 24 hours reached 80% of the daily question cap (${local.size.public_calls})."
  namespace           = var.metrics_namespace
  metric_name         = "Answers"
  dimensions          = { Environment = local.name } # the same value as AR_ENV
  statistic           = "Sum"
  period              = 86400
  evaluation_periods  = 1
  threshold           = local.size.public_calls * 0.8
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
}

# The public Operations page (/ops on the site; agentic_reporting/core/ops.py): two read-only routes on
# the agent service. Every /api route is declared on API Gateway (no catch-all); the stage's
# throttling covers them, and the service caches the summary for 60 s.
resource "aws_apigatewayv2_route" "ops" {
  for_each  = local.service_on ? toset(["GET /api/ops", "GET /api/ops/trace/{key}"]) : toset([])
  api_id    = aws_apigatewayv2_api.api.id
  route_key = each.value
  target    = "integrations/${aws_apigatewayv2_integration.chat.id}"
}
