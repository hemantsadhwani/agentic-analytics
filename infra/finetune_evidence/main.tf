# The vLLM evidence run for the question reader (ADR-0032, plan phase 8).
#
#   one EC2 g5.xlarge (NVIDIA A10G, 24 GB) in its own VPC, no inbound access at all
#     -> user-data fetches run.sh + bench.py + bench_prompts.json from S3 (inputs written here)
#     -> vLLM serves Qwen3-4B-Instruct-2507 (Apache-2.0) on localhost; bench.py measures the matrix
#     -> results + logs to s3://<dev artifacts>/evidence/vllm/<run_id>/; then the box powers off,
#        and power-off TERMINATES it (instance_initiated_shutdown_behavior)
#   Hard stop: `shutdown -h +max_minutes` is the first line of user-data. Watched via S3 / SSM only.
#
# Applied, evidenced, destroyed (docs/evidence/vllm_bench.md). It never touches the default VPC
# (the trading bot's): its own VPC is 10.41.0.0/16. State is local (infra/**/*.tfstate is git-ignored).
terraform {
  required_version = ">= 1.9"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.70" }
  }
}

provider "aws" {
  region  = var.region
  profile = var.aws_profile
  default_tags {
    tags = {
      project    = "agentic"
      app        = "agentic-ref"
      env        = "finetune-evidence"
      managed_by = "terraform"
    }
  }
}

data "aws_caller_identity" "this" {}
data "aws_availability_zones" "up" { state = "available" }

locals {
  name       = var.name
  account_id = data.aws_caller_identity.this.account_id
  bucket     = "${var.dev_name}-artifacts-${local.account_id}"
  run_prefix = "evidence/vllm/${var.run_id}"
  inputs     = "${local.run_prefix}/inputs"
  adapters   = "finetune/adapters"
  modes      = var.adapters == "" ? var.modes : "adapter"
}
