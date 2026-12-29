# One CloudWatch dashboard per environment (ADR-0037): "<name>-overview". It only READS what is
# already there: the answer metrics (observability.tf), each function's Lambda metrics, the alarms,
# and the answer lines in the logs. It creates no metric and no alarm.
#
#   row 1  answers and errors · answer seconds (p50, p95) · cost per hour (our own metrics)
#   row 2  errors and p95 duration of every function of the environment
#   row 3  the alarms' state · the slowest answers of the period, each with its trace id
#          (python infra/trace_show.py <name> <trace id> prints that trace as a tree)
#   row 4  one line for each agent: tasks, errors, p50 and p95 seconds. Read from the span lines
#          (invoke_agent <agent>, ADR-0037); a query reads a few MB, so it costs almost nothing.
#
# The deploy role may manage dashboards named aref-dev-* and aref-prod-* (bootstrap statement
# AppDashboards, applied 17 Dec 2026). The first three dashboards of an account are free; after
# that one costs $3 a month. No targets are drawn: they come from a week of measured numbers.

locals {
  # The functions this environment runs, by role, in the order the dashboard shows them.
  dash_functions = concat(
    local.service_on ? [aws_lambda_function.service[0].function_name] : [aws_lambda_function.chat.function_name],
    local.agui_on ? [aws_lambda_function.agui[0].function_name] : [],
    local.demand_on ? [aws_lambda_function.demand[0].function_name, aws_lambda_function.demand_worker[0].function_name] : [],
    length(aws_lambda_function.report) > 0 ? [aws_lambda_function.report[0].function_name] : [],
    local.pipeline_on ? [aws_lambda_function.pipeline[0].function_name] : [],
  )

  # The log groups that hold the answer lines (event "answer_metrics", metrics.py).
  dash_answer_logs = concat(
    local.service_on ? ["/aws/lambda/${aws_lambda_function.service[0].function_name}"] : ["/aws/lambda/${aws_lambda_function.chat.function_name}"],
    local.agui_on ? ["/aws/lambda/${aws_lambda_function.agui[0].function_name}"] : [],
  )

  dash_alarms = concat(
    [aws_cloudwatch_metric_alarm.chat_errors.arn],
    aws_cloudwatch_metric_alarm.stream_errors[*].arn,
    aws_cloudwatch_metric_alarm.demand_errors[*].arn,
    aws_cloudwatch_metric_alarm.demand_worker_errors[*].arn,
    aws_cloudwatch_metric_alarm.pipeline_errors[*].arn,
    aws_cloudwatch_metric_alarm.report_failures[*].arn,
    aws_cloudwatch_metric_alarm.budget_near_cap[*].arn,
    [for alarm in aws_cloudwatch_metric_alarm.counted : alarm.arn],
  )

  # Cut to nothing when the metrics are off (a conditional cannot pick between tuples).
  dash_answer_widgets = [
    { type = "metric", x = 0, y = 0, width = 8, height = 6, properties = {
      title = "Answers and errors (count per 5 min)", region = local.region, view = "timeSeries", period = 300, stat = "Sum"
      metrics = [
        [var.metrics_namespace, "Answers", "Environment", local.name, { label = "answers" }],
        [var.metrics_namespace, "AnswerErrors", "Environment", local.name, { label = "errors", color = "#d62728" }],
      ]
    } },
    { type = "metric", x = 8, y = 0, width = 8, height = 6, properties = {
      title = "Answer time (seconds)", region = local.region, view = "timeSeries", period = 300
      metrics = [
        [var.metrics_namespace, "AnswerSeconds", "Environment", local.name, { stat = "p50", label = "p50" }],
        [var.metrics_namespace, "AnswerSeconds", "Environment", local.name, { stat = "p95", label = "p95" }],
      ]
    } },
    { type = "metric", x = 16, y = 0, width = 8, height = 6, properties = {
      title   = "Model cost (USD per hour)", region = local.region, view = "timeSeries", period = 3600, stat = "Sum"
      metrics = [[var.metrics_namespace, "AnswerCostUsd", "Environment", local.name, { label = "cost" }]]
    } },
  ]
  dash_answers = slice(local.dash_answer_widgets, 0, var.metrics_namespace != "" ? 3 : 0)

  dash_lambda = [
    { type = "metric", x = 0, y = 6, width = 12, height = 6, properties = {
      title   = "Function errors (count per 5 min)", region = local.region, view = "timeSeries", period = 300, stat = "Sum"
      metrics = [for f in local.dash_functions : ["AWS/Lambda", "Errors", "FunctionName", f, { label = f }]]
    } },
    { type = "metric", x = 12, y = 6, width = 12, height = 6, properties = {
      title   = "Function duration p95 (ms)", region = local.region, view = "timeSeries", period = 300, stat = "p95"
      metrics = [for f in local.dash_functions : ["AWS/Lambda", "Duration", "FunctionName", f, { label = f }]]
    } },
  ]

  dash_bottom = [
    { type = "alarm", x = 0, y = 12, width = 8, height = 6, properties = {
      title = "Alarms", alarms = local.dash_alarms
    } },
    { type = "log", x = 8, y = 12, width = 16, height = 6, properties = {
      title  = "Slowest answers (open one: python infra/trace_show.py ${local.name} <trace_id>)"
      region = local.region, view = "table"
      query = join(" | ", concat([for g in local.dash_answer_logs : "SOURCE '${g}'"], [
        "filter event = \"answer_metrics\"",
        "fields @timestamp, route, status, AnswerSeconds, AnswerCostUsd, trace_id",
        "sort AnswerSeconds desc",
        "limit 20",
      ]))
    } },
    { type = "log", x = 0, y = 18, width = 24, height = 6, properties = {
      title  = "Each agent: tasks, errors, seconds"
      region = local.region, view = "table"
      query = join(" | ", concat([for f in local.dash_functions : "SOURCE '/aws/lambda/${f}'"], [
        "filter event = \"span\" and name like /^invoke_agent/",
        "parse name \"invoke_agent *\" as agent",
        "stats count(*) as tasks, sum(status = \"ERROR\") as errors, pct(ms, 50) / 1000 as p50_seconds, pct(ms, 95) / 1000 as p95_seconds by agent",
        "sort tasks desc",
      ]))
    } },
  ]
}

resource "aws_cloudwatch_dashboard" "overview" {
  count          = var.dashboard_enabled ? 1 : 0
  dashboard_name = "${local.name}-overview"
  dashboard_body = jsonencode({ widgets = concat(local.dash_answers, local.dash_lambda, local.dash_bottom) })
}
