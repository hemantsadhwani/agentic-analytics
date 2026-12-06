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
