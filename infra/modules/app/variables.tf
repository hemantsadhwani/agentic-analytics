# Everything an environment may change. dev and prod call the same module with different values.

variable "name" {
  description = "Prefix of every resource name, e.g. aref-dev. Never 'agentic-demo' (another stack)."
  type        = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,20}$", var.name)) && !startswith(var.name, "agentic-demo")
    error_message = "name: 3-21 lowercase letters, digits or '-', and never starting with 'agentic-demo'."
  }
}

variable "chat_lambda_zip" {
  description = "Path of the chat Lambda zip built by infra/build_chat_lambda.py."
  type        = string
}

variable "site_dir" {
  description = "Folder of the static site (infra/site)."
  type        = string
}

variable "chat_model" {
  description = "Bedrock model for SQL, answers and the forecast tool pick (Converse API)."
  type        = string
  default     = "google.gemma-3-12b-it"
}

variable "embed_model" {
  description = "Bedrock embedding model for the document index."
  type        = string
  default     = "amazon.titan-embed-text-v2:0"
}

variable "api_enabled" {
  description = "Kill switch. false: every question gets 503 and no model is called."
  type        = bool
  default     = true
}

variable "daily_call_cap" {
  description = "Questions admitted per UTC day, across all visitors."
  type        = number
  default     = 300
}

variable "daily_usd_cap" {
  description = "Model spend admitted per UTC day, in US dollars (list-price estimate)."
  type        = number
  default     = 1
}

variable "api_rate_limit" {
  description = "Steady requests per second for the whole API."
  type        = number
  default     = 2
}

variable "api_burst_limit" {
  description = "Short burst of requests the API accepts above the steady rate."
  type        = number
  default     = 5
}

variable "chat_memory_mb" {
  description = "Chat Lambda memory. More memory also means more CPU, so a faster cold start."
  type        = number
  default     = 1024
}

variable "lambda_concurrency" {
  description = "Reserved concurrency for the chat Lambda; null = unreserved (needs account headroom)."
  type        = number
  default     = null
}

variable "forecast_check_seconds" {
  description = "How often (at most) the chat Lambda asks S3 whether the forecast store changed."
  type        = number
  default     = 300
}

variable "log_retention_days" {
  description = "CloudWatch log retention for every log group of this environment."
  type        = number
  default     = 14
}

variable "noncurrent_version_days" {
  description = "Old versions of artifacts (a replaced forecast store) are deleted after this many days."
  type        = number
  default     = 30
}

variable "force_destroy" {
  description = "true: terraform destroy empties the buckets first (dev). false: destroy refuses non-empty buckets (prod)."
  type        = bool
  default     = false
}
