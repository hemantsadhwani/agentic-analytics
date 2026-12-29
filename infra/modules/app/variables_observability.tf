# Observability settings (ADR-0037): what the functions do with traces and metrics. They reach
# the code only as the environment observability.tf builds (local.observability_env).

variable "release" {
  description = "The release these functions run, release-<sha7>: on every model call's span (ADR-0057). \"\": no name, the spans say \"local\"."
  type        = string
  default     = ""
  validation {
    condition     = can(regex("^(release-[0-9a-f]{7})?$", var.release))
    error_message = "release is \"\" or release-<7 hex digits>."
  }
}

variable "trace_export" {
  description = "Where spans go. \"log\": one JSON line per span on stdout, so into the function's own log group (no new permission). \"otlp\": an OTLP endpoint (needs a permission this release does not grant). \"off\": no tracing."
  type        = string
  default     = "log"
  validation {
    condition     = contains(["off", "log", "otlp"], var.trace_export)
    error_message = "trace_export is one of \"off\", \"log\" or \"otlp\"."
  }
}

variable "metrics_namespace" {
  description = "CloudWatch namespace of the answer metrics the functions print as Embedded Metric Format lines (Answers, AnswerErrors, AnswerSeconds, AnswerCostUsd; one dimension, Environment). \"\" switches the metric lines and the budget alarm off."
  type        = string
  default     = "Aref"
  validation {
    condition = var.metrics_namespace == "" || (can(regex("^[A-Za-z0-9._/#:-]{1,255}$", var.metrics_namespace))
    && !startswith(var.metrics_namespace, "AWS/"))
    error_message = "metrics_namespace is \"\" or a CloudWatch namespace (letters, digits, . _ / # : -) that does not start with AWS/ (reserved)."
  }
}

variable "dashboard_enabled" {
  description = "Create the environment's CloudWatch dashboard \"<name>-overview\" (reads existing metrics and logs only)."
  type        = bool
  default     = true
}
