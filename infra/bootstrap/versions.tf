# The bootstrap stack (ADR-0026): applied ONCE, by a person, with the builder profile.
# It makes what CI needs before CI can run: the Terraform state bucket, GitHub's OIDC provider
# (or finds the one the account already has), the workload permissions boundary, and the
# deploy role GitHub Actions takes on. Its own state stays here, local and git-ignored,
# because the state bucket is made HERE (a stack cannot keep its state in a bucket it creates).
terraform {
  required_version = ">= 1.11"

  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.70" } # the same pin as the app stacks
  }
}

provider "aws" {
  region  = var.region
  profile = var.aws_profile == "" ? null : var.aws_profile
  default_tags {
    tags = {
      project    = "agentic-ref"
      stack      = "bootstrap"
      managed_by = "terraform"
    }
  }
}

data "aws_caller_identity" "me" {}

locals {
  account_id    = data.aws_caller_identity.me.account_id
  state_bucket  = "aref-tfstate-${local.account_id}" # bucket names are global: the id makes it unique
  boundary_name = "aref-workload-boundary"
  boundary_arn  = "arn:aws:iam::${local.account_id}:policy/${local.boundary_name}"
}
