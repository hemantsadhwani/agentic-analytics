variable "region" {
  type    = string
  default = "ap-south-1"
}

variable "aws_profile" {
  description = "CLI profile of the builder user. \"\" (CI): the credentials in the environment (OIDC)."
  type        = string
  default     = "agentic"
}

variable "pipeline_image_uri" {
  description = <<-EOT
    The pipeline image dev built and ran, by digest:
    <account>.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-pipeline@sha256:<64 hex>.
    No default on purpose: an apply without it would delete the pipeline Lambda.
  EOT
  type        = string
  validation {
    condition     = can(regex("^[0-9]{12}[.]dkr[.]ecr[.][a-z0-9-]+[.]amazonaws[.]com/aref-dev-pipeline@sha256:[0-9a-f]{64}$", var.pipeline_image_uri))
    error_message = "pipeline_image_uri: <account>.dkr.ecr.<region>.amazonaws.com/aref-dev-pipeline@sha256:<64 hex>."
  }
}

variable "api_enabled" {
  description = "Kill switch: apply with api_enabled=false and every question gets 503, no model is called."
  type        = bool
  default     = true
}

variable "pipeline_schedule_enabled" {
  description = "The monthly forecast run (02:00 UTC on the 1st). On in prod."
  type        = bool
  default     = true
}

variable "alarm_email" {
  description = "Where prod alarm notices go (GitHub variable PROD_ALARM_EMAIL). \"\": no e-mail."
  type        = string
  default     = ""
}

variable "allow_destroy" {
  description = "Only destroy.yml sets it: buckets may be emptied and the user pool deleted."
  type        = bool
  default     = false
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

variable "kg_graph_id" {
  description = "Neptune graph id from `python infra/neptune_graph.py ensure --name aref-prod-kg` (the deploy workflow passes it). \"\": no graph route."
  type        = string
  default     = ""
}

variable "service_image_uri" {
  description = <<-EOT
    The agent service image dev built and ran (ADR-0029), by digest:
    <account>.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-service@sha256:<64 hex>.
    "" (default): the API keeps the zip chat function (a release made before the service image).
  EOT
  type        = string
  default     = ""
  validation {
    condition     = var.service_image_uri == "" || can(regex("^[0-9]{12}[.]dkr[.]ecr[.][a-z0-9-]+[.]amazonaws[.]com/aref-dev-service@sha256:[0-9a-f]{64}$", var.service_image_uri))
    error_message = "service_image_uri: \"\" or <account>.dkr.ecr.<region>.amazonaws.com/aref-dev-service@sha256:<64 hex>."
  }
}

variable "agui_origin_host" {
  description = "The AG-UI streaming function URL's host: this stack's own output agui_url_host, passed back by the deploy workflow (infra/modules/app/agui.tf says why). \"\": /api/agui and /api/me/agui not routed yet."
  type        = string
  default     = ""
}

variable "reader_model_arn" {
  description = "The tuned question reader's custom-model deployment ARN (ADR-0032), from the GitHub variable READER_MODEL_ARN_PROD. \"\": reader off."
  type        = string
  default     = ""
}

variable "investigate_enabled" {
  description = "Kill switch for \"why did it change\" investigations (ADR-0035) in this environment. false: answered as before the feature."
  type        = bool
  default     = true
}

variable "planner_mode" {
  description = "When an investigation asks the planner model (ADR-0035): when_needed, always (the way back) or never."
  type        = string
  default     = "when_needed"
}

variable "demand_enabled" {
  description = "Kill switch for the demand-planning agent (ADR-0036) in this environment. false: the sales assistant hides reviews and calls nothing; every resource stays."
  type        = bool
  default     = true
}

variable "ingest_enabled" {
  description = "Document ingestion (ADR-0038) in this environment. false: no uploads bucket, function, state machine or rules; the chat keeps its built-in documents."
  type        = bool
  default     = true
}

# The switches that name a GitHub variable get their value from it in a promote (promote.yml), so a switch needs no
# new release. The order: docs/runbooks/prod_and_deploys.md, part H. The defaults here hold when it is unset.
variable "sales_pipeline_enabled" {
  description = "The sales data pipeline (ADR-0047) in this environment. false: nothing of it exists. The owner applies its bootstrap lines first. GitHub variable PROD_SALES_PIPELINE."
  type        = bool
  default     = false
}

variable "sales_warehouse" {
  description = "Aurora DSQL for sales and forecasts (ADR-0050): off, load (filled, not read) or read. The owner applies its bootstrap lines first. GitHub variable PROD_SALES_WAREHOUSE."
  type        = string
  default     = "off"
}

variable "guardrail_enabled" {
  description = "Bedrock Guardrails on the chat, after the code guards (ADR-0034). False deletes the guardrail; the code guards carry on."
  type        = bool
  default     = true
}

variable "document_screening_enabled" {
  description = "Screen every uploaded document before it is stored (ADR-0048). Needs the bootstrap rights and the sender list first (docs/runbooks/document_screening.md)."
  type        = bool
  default     = false
}

variable "ingest_approved_senders" {
  description = "Who may upload: JSON, S3 principal id -> name. In CI it comes from the GitHub secret INGEST_APPROVED_SENDERS_PROD: deploy logs are public."
  type        = string
  default     = ""
  sensitive   = true
}

variable "secrets_manager_enabled" {
  description = "Keep the sales assistant's client secret in Secrets Manager ($0.40 a month). Needs the bootstrap rights first."
  type        = bool
  default     = false
}

variable "control_tower_enabled" {
  description = "The Sales Control Tower (ADR-0053) in this environment. false: only its routes exist, and they say that it is switched off. Runbook: docs/runbooks/control_tower.md. GitHub variable PROD_CONTROL_TOWER."
  type        = bool
  default     = false
}

variable "long_investigations_enabled" {
  description = "Long investigations (ADR-0049) in this environment. false: nothing of them exists. Before true: the bootstrap lines and the index of docs/runbooks/long_investigations.md. GitHub variable PROD_LONG_INVESTIGATIONS."
  type        = bool
  default     = false
}

variable "improvement_enabled" {
  description = "The improvement team's weekly run (ADR-0058) in this environment. false: nothing of it exists. Off in prod: it works on what dev recorded. GitHub variable PROD_IMPROVEMENT."
  type        = bool
  default     = false
}

variable "improvement_github_subject" {
  description = "The github_subject of infra/bootstrap: who may read the diagnoses from GitHub Actions. Empty: no such role, so improve.yml cannot run."
  type        = string
  default     = ""
}

variable "release" {
  description = "The release this environment runs, release-<sha7> (promote.yml sets TF_VAR_release); on every model call's span (ADR-0057)."
  type        = string
  default     = ""
}

variable "tickets_enabled" {
  description = "The tickets function (ADR-0055) in this environment. false: nothing in tickets.tf exists. Runbook: docs/runbooks/tickets_and_jira.md. GitHub variable PROD_TICKETS."
  type        = bool
  default     = false
}

variable "jira_secret_name" {
  description = "Name of the Secrets Manager secret with the Jira account. Empty: Jira is off. GitHub variable PROD_JIRA_SECRET_NAME."
  type        = string
  default     = ""
}
