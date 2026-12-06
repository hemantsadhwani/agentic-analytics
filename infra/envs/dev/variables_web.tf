variable "auth_enabled" {
  description = "Sign-in and the web gate (ADR-0025). false: no user pool, no signed-in routes, no web tables."
  type        = bool
  default     = true
}

# "Continue with Google" (ADR-0028). Put both in google.auto.tfvars in this folder (git-ignored);
# CI passes TF_VAR_google_client_id / TF_VAR_google_client_secret from GitHub secrets.
variable "google_client_id" {
  description = "The Google OAuth client id. \"\": Google sign-in off."
  type        = string
  default     = ""
}

variable "google_client_secret" {
  description = "The Google OAuth client secret. Never in a committed file."
  type        = string
  default     = ""
  sensitive   = true
}
