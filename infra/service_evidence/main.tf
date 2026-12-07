# The agent service on ECS Fargate: the evidence run for ADR-0029.
#
#   browser/curl -> CloudFront (HTTPS) --x-origin-verify--> ALB (only CloudFront's IP ranges;
#                   no secret header = 403 at the listener) -> Fargate task (arm64, :8080)
#                     -> Bedrock (Gemma 3 12B, Titan) in-region
#                     -> the dev environment's state: DynamoDB tables, S3 pages and forecast
#                        store, the report Lambda (the same environment, a second runtime)
#
# The SAME image the Lambda runs (infra/service/Dockerfile), built here by CodeBuild.
# This stack is applied, evidenced and destroyed (docs/runbooks/service_on_ecs.md). It never
# touches the default VPC (the trading bot's): it builds its own VPC, 10.40.0.0/16.
#
# State is local (infra/**/*.tfstate is git-ignored): this stack is short-lived by design.
terraform {
  required_version = ">= 1.9"
  required_providers {
    aws    = { source = "hashicorp/aws", version = "~> 5.70" }
    random = { source = "hashicorp/random", version = "~> 3.6" }
  }
}

provider "aws" {
  region  = var.region
  profile = var.aws_profile
  default_tags {
    tags = {
      project    = "agentic"
      app        = "agentic-ref"
      env        = "service-evidence"
      managed_by = "terraform"
    }
  }
}

data "aws_caller_identity" "this" {}
data "aws_availability_zones" "up" { state = "available" }

locals {
  name       = var.name
  account_id = data.aws_caller_identity.this.account_id
  azs        = slice(data.aws_availability_zones.up.names, 0, 2)
  dev        = var.dev_name
  # The dev environment this runtime serves (made by infra/envs/dev; read, never changed here).
  dev_artifacts   = "${local.dev}-artifacts-${local.account_id}"
  dev_state       = "${local.dev}-state"
  dev_checkpoints = "${local.dev}-checkpoints"
  dev_report_fn   = "${local.dev}-report"
  forecast_key    = "forecast/forecast_store.sqlite"
  web_prefix      = "reports"
  image           = "${aws_ecr_repository.service.repository_url}:${var.image_tag}"
}
