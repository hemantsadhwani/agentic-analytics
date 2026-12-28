# Settings of sign-in and the web gate (auth.tf, web.tf; ADR-0025).

variable "auth_enabled" {
  description = "Sign-in (Cognito) and the signed-in routes: per-user chat and the report gate. false: none of it exists."
  type        = bool
  default     = true
}

variable "four_eyes" {
  description = "true: the person who started a report run may not approve it (another approver must)."
  type        = bool
  default     = true
}

variable "report_runs_per_user" {
  description = "Report runs one user may start per UTC day."
  type        = number
  default     = 3
}

variable "report_runs_per_day" {
  description = "Report runs the whole team may start per UTC day."
  type        = number
  default     = 20
}

variable "web_daily_calls_per_user" {
  description = "Signed-in questions one user may ask per UTC day."
  type        = number
  default     = 50
}

variable "web_daily_calls_total" {
  description = "Signed-in questions admitted per UTC day, all users together."
  type        = number
  default     = 500
}

variable "web_daily_usd_per_user" {
  description = "Model dollars one signed-in person may spend a day, so that one person cannot use up everybody's cap (daily_usd_cap)."
  type        = number
  default     = 0.1
}

variable "report_timeout_s" {
  description = "Most seconds one report run may take (the report Lambda's timeout)."
  type        = number
  default     = 300
}

# "Continue with Google" (auth.tf, ADR-0028). Both empty (the default): no Google provider,
# and the plan is exactly what it was before. Values come from Google Cloud's "Clients" page.
variable "google_client_id" {
  description = "The Google OAuth client id (<number>-<letters>.apps.googleusercontent.com). \"\": Google sign-in off."
  type        = string
  default     = ""
}

variable "google_client_secret" {
  description = "The Google OAuth client secret. Never in a committed file: a git-ignored google.auto.tfvars, or TF_VAR_google_client_secret in CI."
  type        = string
  default     = ""
  sensitive   = true
  validation {
    condition     = (var.google_client_secret == "") == (var.google_client_id == "")
    error_message = "Set google_client_id and google_client_secret together, or neither."
  }
}

# The AG-UI stream (agui.tf, ADR-0031).
variable "agui_concurrency" {
  description = "Most AG-UI streams running at once (the streaming function's reserved concurrency). A cap, not provisioned: nothing runs while idle."
  type        = number
  default     = 5
  validation {
    condition     = var.agui_concurrency >= 1 && var.agui_concurrency <= 50
    error_message = "agui_concurrency: 1 to 50."
  }
}

variable "agui_timeout_s" {
  description = "Most seconds one AG-UI stream may run (the streaming function's timeout). Not bound by API Gateway's 30 s."
  type        = number
  default     = 120
  validation {
    condition     = var.agui_timeout_s >= 30 && var.agui_timeout_s <= 900
    error_message = "agui_timeout_s: 30 to 900 seconds."
  }
}

variable "agui_origin_host" {
  description = <<-EOF2
    The streaming function URL's host, <url-id>.lambda-url.<region>.on.aws: this stack's own
    output agui_url_host, passed back in by the deploy (agui.tf says why it cannot be a reference).
    "" (default): /api/agui and /api/me/agui are not routed to it yet.
  EOF2
  type        = string
  default     = ""
  validation {
    condition     = var.agui_origin_host == "" || can(regex("^[a-z0-9]+[.]lambda-url[.][a-z0-9-]+[.]on[.]aws$", var.agui_origin_host))
    error_message = "agui_origin_host: \"\" or <url-id>.lambda-url.<region>.on.aws (the output agui_url_host)."
  }
}
