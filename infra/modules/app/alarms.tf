# The SNS topic every alarm notifies, the /api alarm and the pipeline alarm. The other alarms
# (stream, demand agent, demand worker, budget near its cap) are in observability.tf.
# The e-mail subscription exists only if var.alarm_email is set (AWS then sends a confirmation
# mail; nothing arrives until it is clicked).

resource "aws_sns_topic" "alarms" {
  name = "${local.name}-alarms"
}

resource "aws_sns_topic_subscription" "email" {
  count     = var.alarm_email != "" ? 1 : 0
  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

# The /api alarm. Its name is its identity (a new name would replace it): kept as created.
# Once the service function serves /api (ADR-0029), the zip chat function gets no traffic, so
# the alarm reads the service function's errors plus the HTTP API's 5xx (local.api_error_metrics,
# observability.tf) with metric math; before that, the zip function's errors, as it always did.
# Either way it is an in-place update: only alarm_name forces a new alarm.
resource "aws_cloudwatch_metric_alarm" "chat_errors" {
  alarm_name = "${local.name}-chat-errors"
  alarm_description = (local.service_on
    ? "The /api function ${aws_lambda_function.service[0].function_name} failed (an exception or a timeout), or the HTTP API answered 5xx, at least once in 5 minutes."
  : "The chat Lambda failed (an exception or a timeout) at least once in 5 minutes.")
  # one metric (the zip function) or metric math (the service function and the API): never both
  namespace           = local.service_on ? null : "AWS/Lambda"
  metric_name         = local.service_on ? null : "Errors"
  dimensions          = local.service_on ? null : { FunctionName = aws_lambda_function.chat.function_name }
  statistic           = local.service_on ? null : "Sum"
  period              = local.service_on ? null : 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching" # no traffic is not an error
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]

  dynamic "metric_query" {
    for_each = local.api_error_metrics
    content {
      id = metric_query.value.id
      metric {
        namespace   = metric_query.value.namespace
        metric_name = metric_query.value.metric
        dimensions  = metric_query.value.dimensions
        period      = 300
        stat        = "Sum"
      }
    }
  }
  dynamic "metric_query" {
    for_each = local.service_on ? ["failures"] : []
    content {
      id          = metric_query.value
      expression  = "fn_errors + api_5xx" # metric math counts a missing point as 0
      label       = "Service function errors + HTTP API 5xx"
      return_data = true
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "pipeline_errors" {
  count               = local.pipeline_on ? 1 : 0
  alarm_name          = "${local.name}-pipeline-errors"
  alarm_description   = "The forecast pipeline Lambda failed. It is not retried: read its log."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.pipeline[0].function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
}
