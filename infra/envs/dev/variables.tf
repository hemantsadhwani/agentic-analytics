variable "region" {
  type    = string
  default = "ap-south-1"
}

variable "aws_profile" {
  description = "CLI profile of the builder user. \"\" (CI): the credentials in the environment (OIDC)."
  type        = string
  default     = "agentic"
}

variable "api_enabled" {
  description = "Kill switch: terraform apply -var api_enabled=false pauses every question (503)."
  type        = bool
  default     = true
}

variable "kg_graph_id" {
  description = "Neptune graph id from `python infra/neptune_graph.py ensure --name aref-dev-kg` (the deploy workflow passes it). \"\": no graph route."
  type        = string
  default     = ""
}

variable "agui_origin_host" {
  description = "The AG-UI streaming function URL's host: this stack's own output agui_url_host, passed back by the deploy workflow (infra/modules/app/agui.tf says why). \"\": /api/agui and /api/me/agui not routed yet."
  type        = string
  default     = ""
}

variable "reader_model_arn" {
  description = "The tuned question reader's custom-model deployment ARN (ADR-0032), from the GitHub variable READER_MODEL_ARN_DEV. \"\": reader off."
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

variable "sales_pipeline_enabled" {
  description = "The sales data pipeline (ADR-0047) in this environment. false: nothing of it exists. The owner applies its bootstrap lines first."
  type        = bool
  default     = true
}

variable "sales_warehouse" {
  description = "Aurora DSQL for sales and forecasts (ADR-0050): off, load (filled, not read) or read. The owner applies its bootstrap lines first."
  type        = string
  default     = "read"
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
  description = "Who may upload: JSON, S3 principal id -> name. In CI it comes from the GitHub secret INGEST_APPROVED_SENDERS_DEV: deploy logs are public."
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
  description = "The Sales Control Tower (ADR-0053) in this environment. false: only its routes exist, and they say that it is switched off. Runbook: docs/runbooks/control_tower.md."
  type        = bool
  default     = true
}

variable "long_investigations_enabled" {
  description = "Long investigations (ADR-0049) in this environment. false: nothing of them exists. Before true: the bootstrap lines and the index of docs/runbooks/long_investigations.md. On in dev since 28 Dec 2026."
  type        = bool
  default     = true
}

variable "improvement_enabled" {
  description = "The improvement team's weekly run (ADR-0058) in this environment. false: nothing of it exists. On in dev."
  type        = bool
  default     = true
}

variable "improvement_github_subject" {
  description = "The github_subject of infra/bootstrap: who may read the diagnoses from GitHub Actions. Empty: no such role, so improve.yml cannot run."
  type        = string
  default     = ""
}

variable "release" {
  description = "The release this environment runs, release-<sha7> (deploy.yml passes it); on every model call's span (ADR-0057)."
  type        = string
  default     = ""
}

variable "tickets_enabled" {
  description = "The tickets function (ADR-0055) in this environment. false: nothing in tickets.tf exists. Runbook: docs/runbooks/tickets_and_jira.md."
  type        = bool
  default     = true
}

variable "jira_secret_name" {
  description = "Name of the Secrets Manager secret with the Jira account. Empty: Jira is off."
  type        = string
  default     = "aref-dev-jira"
}
