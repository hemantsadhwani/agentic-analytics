# The backup model (agentic_reporting/core/providers/backup.py): when the chat model is busy, down or
# retired, the same call goes once to this one. For the chat (api, stream) and the report worker.
#
# Cost: nothing until it is used. DeepSeek V3.2 costs about seven times Gemma per report, and the
# daily cap counts its real price, so a long outage ends in "today's budget is used up", not in a
# large bill. The alarm below says that the backup is working, because users will not notice.

variable "backup_model" {
  description = "Bedrock model that answers once when the chat model cannot. \"\": no backup."
  type        = string
  default     = "deepseek.v3.2"
  validation {
    condition     = can(regex("^([a-z0-9][a-z0-9.:-]+)?$", var.backup_model))
    error_message = "backup_model is \"\" or a Bedrock foundation-model id such as deepseek.v3.2."
  }
}

locals {
  backup_env = var.backup_model == "" ? {} : { BACKUP_MODEL = var.backup_model }
  # What the chat and the report worker may call for their words: the chat model and its backup.
  writer_model_arns = [for m in distinct(compact([var.chat_model, var.backup_model])) :
  "arn:aws:bedrock:${local.region}::foundation-model/${m}"]
}

# Counted by the code (metrics.count): one metric each, so about $0.10 a month each.
locals {
  counted_alarms = var.metrics_namespace == "" ? {} : {
    model-backups = {
      metric = "ModelBackups"
      why    = "The chat model could not answer and the backup model did, at least once in 5 minutes. The log lines model_backup say why."
    }
    guardrail-skipped = {
      metric = "GuardrailSkipped"
      why    = "A Bedrock guardrail check failed and the answer went on without it, at least once in 5 minutes. The code guards ran. The log lines guardrail_skipped say why."
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "counted" {
  for_each            = local.counted_alarms
  alarm_name          = "${local.name}-${each.key}"
  alarm_description   = each.value.why
  namespace           = var.metrics_namespace
  metric_name         = each.value.metric
  dimensions          = { Environment = local.name } # the same value as AR_ENV
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
}
