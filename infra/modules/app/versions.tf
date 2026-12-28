# The app module: every resource of one environment (dev now, prod later), all names built
# from var.name ("aref-dev"). The provider (region, profile, default tags) is set by the
# environment root that calls this module (infra/envs/<env>/main.tf), never here.
terraform {
  required_version = ">= 1.11" # write-only arguments: a value that stays out of the state (learning.tf)
  required_providers {
    aws    = { source = "hashicorp/aws", version = "~> 5.87" }
    random = { source = "hashicorp/random", version = "~> 3.7" }
  }
}

data "aws_caller_identity" "this" {}
data "aws_region" "this" {}

locals {
  name       = var.name
  account_id = data.aws_caller_identity.this.account_id
  region     = data.aws_region.this.name
  # The S3 keys the chat Lambda reads and the pipeline writes (ADR-0023).
  forecast_key = "forecast/forecast_store.sqlite"
}
