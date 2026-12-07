variable "pipeline_image_tag" {
  description = "\"\" until CodeBuild has pushed an image; then the tag it pushed (runbook step 16)."
  type        = string
  default     = ""
}

variable "pipeline_schedule_enabled" {
  description = "Monthly pipeline run. Off in dev: run it by hand (runbook)."
  type        = bool
  default     = false
}

variable "alarm_email" {
  description = "Where alarm notices go. \"\": no subscription."
  type        = string
  default     = ""
}

variable "mcp_lambda_enabled" {
  description = "The forecast MCP server as its own Lambda (IAM auth); the chat then calls it over HTTP."
  type        = bool
  default     = false
}

variable "service_image_tag" {
  description = "The agent service image tag deploy.yml built (ADR-0029). \"\": the API keeps the zip chat function."
  type        = string
  default     = ""
}
