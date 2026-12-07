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
