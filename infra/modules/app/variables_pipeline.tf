# Variables of the cloud pipeline, the alarms and the optional MCP Lambda (stage 2, ADR-0023).

variable "pipeline_image_tag" {
  description = <<-EOT
    The pipeline image tag in ECR. "" (the default) means the image does not exist yet, so the
    pipeline Lambda, its schedule and its alarm are NOT created. The runbook: apply, upload the
    source, run CodeBuild, then apply again with the tag CodeBuild pushed.
  EOT
  type        = string
  default     = ""
}

variable "pipeline_schedule_enabled" {
  description = "Run the pipeline on its monthly schedule. false: the schedule exists but is DISABLED."
  type        = bool
  default     = false
}

variable "pipeline_schedule" {
  description = "When the pipeline runs (EventBridge Scheduler expression, UTC). Default: 02:00 on the 1st."
  type        = string
  default     = "cron(0 2 1 * ? *)"
}

variable "pipeline_memory_mb" {
  description = "Pipeline Lambda memory. 1,769 MB is one full vCPU; the run uses one thread and peaked at 328 MB locally."
  type        = number
  default     = 2048
}

variable "pipeline_timeout_seconds" {
  description = "Pipeline Lambda timeout (Lambda's maximum is 900). One local run took 30 s."
  type        = number
  default     = 900
}

variable "pipeline_architecture" {
  description = "CPU of the pipeline image and Lambda. Every pinned wheel exists for arm64 (infra/linux_deps.py)."
  type        = string
  default     = "arm64"
  validation {
    condition     = contains(["arm64", "x86_64"], var.pipeline_architecture)
    error_message = "pipeline_architecture is arm64 or x86_64."
  }
}

variable "data_key" {
  description = "The warehouse file the pipeline reads, in the artifacts bucket."
  type        = string
  default     = "data/adventureworks.sqlite"
}

variable "codebuild_compute_type" {
  description = "CodeBuild machine size. SMALL: 2 vCPU, 3 GB, enough for one docker build."
  type        = string
  default     = "BUILD_GENERAL1_SMALL"
}

variable "alarm_email" {
  description = "E-mail for alarm notices. \"\" (default): the SNS topic exists, with no subscription."
  type        = string
  default     = ""
}

variable "mcp_lambda_enabled" {
  description = "Run the forecast MCP server as its own Lambda (function URL, IAM auth) and point the chat at it."
  type        = bool
  default     = false
}
