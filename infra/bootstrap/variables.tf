variable "region" {
  description = "The one Region the product runs in."
  type        = string
  default     = "ap-south-1"
}

variable "aws_profile" {
  description = "CLI profile of the builder user (an admin of this product, never another project's user)."
  type        = string
  default     = "agentic"
}

variable "github_subject" {
  description = <<-EOT
    The repository part of GitHub's OIDC "sub" claim, without the ":ref:..." or ":environment:..."
    tail. Repositories created after 15 July 2026 use the immutable form with numeric ids:
    "repo:OWNER@OWNER_ID/REPO@REPO_ID". Older ones: "repo:OWNER/REPO". The deploy workflow's
    first job ("Show the OIDC subject") prints the exact value for this repository.
  EOT
  type        = string
  validation {
    condition     = can(regex("^repo:[A-Za-z0-9-]+(@[0-9]+)?/[A-Za-z0-9._-]+(@[0-9]+)?$", var.github_subject))
    error_message = "github_subject: repo:OWNER/REPO or repo:OWNER@OWNER_ID/REPO@REPO_ID, no wildcards, no tail."
  }
}

variable "deploy_branch" {
  description = "The only branch whose runs may deploy dev."
  type        = string
  default     = "main"
}

variable "prod_environment" {
  description = "The GitHub environment whose jobs may deploy prod (it has required reviewers)."
  type        = string
  default     = "prod"
}

variable "create_oidc_provider" {
  description = <<-EOT
    true: make GitHub's OIDC provider in this account. false: the account already has one for
    https://token.actions.githubusercontent.com (an account may hold only one per URL); use it.
    Check first: aws iam list-open-id-connect-providers
  EOT
  type        = bool
  default     = true
}

variable "embed_model" {
  description = "The embeddings model the deploy role may call: Titan, for the document index and the release gate's questions to it."
  type        = string
  default     = "amazon.titan-embed-text-v2:0"
}
