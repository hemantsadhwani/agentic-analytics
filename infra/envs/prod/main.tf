# The prod environment: the SAME app module as dev, with prod settings (ADR-0026).
#
#   one commit --> chat zip + pipeline image, built ONCE --> dev (apply, smoke test)
#              --> a person approves (GitHub environment "prod") --> prod (same zip, same image)
#
# What differs from dev, and only this:
#   * names aref-prod-*, tag env = prod
#   * force_destroy = false: destroy refuses non-empty buckets, Cognito deletion protection is on
#     (destroy.yml first applies allow_destroy = true, after a typed confirmation and an approval)
#   * no image build: no ECR repository, no CodeBuild. The pipeline Lambda runs the image dev
#     built, pinned by digest (var.pipeline_image_uri), so prod runs bytes dev already ran.
#   * the monthly pipeline schedule is ON; alarm e-mails go to var.alarm_email (if set)
#   * no MLflow App: the pipeline keeps its run history in s3://<artifacts>/forecast/mlflow.db
#
# State: S3, key aref/prod/terraform.tfstate, its own lock. Bucket given at init:
#   terraform -chdir=infra/envs/prod init -backend-config="bucket=aref-tfstate-<account>"
terraform {
  required_version = ">= 1.11" # use_lockfile: S3-native state locking, generally available in 1.11

  backend "s3" {
    key          = "aref/prod/terraform.tfstate"
    region       = "ap-south-1"
    encrypt      = true
    use_lockfile = true
  }

  required_providers {
    aws    = { source = "hashicorp/aws", version = "~> 5.70" }
    random = { source = "hashicorp/random", version = "~> 3.6" }
  }
}

provider "aws" {
  region  = var.region
  profile = var.aws_profile == "" ? null : var.aws_profile # "" in CI: OIDC credentials from the environment
  default_tags {
    tags = {
      project    = "agentic-ref"
      env        = "prod"
      managed_by = "terraform"
    }
  }
}

module "app" {
  source          = "../../modules/app"
  name            = "aref-prod"
  chat_lambda_zip = abspath("${path.module}/../../build/chat_lambda.zip") # the zip dev ran
  force_destroy   = var.allow_destroy                                     # false: prod data is not deleted by accident
  api_enabled     = var.api_enabled
  auth_enabled    = true

  google_client_id     = var.google_client_id # "Continue with Google" (ADR-0028)
  google_client_secret = var.google_client_secret

  release                   = var.release # on every model call's span (ADR-0057)
  pipeline_build_enabled    = false
  pipeline_image_uri        = var.pipeline_image_uri
  service_image_uri         = var.service_image_uri # the agent service image dev ran (ADR-0029)
  agui_origin_host          = var.agui_origin_host  # the AG-UI stream's URL host, from this stack's output (ADR-0031)
  pipeline_schedule_enabled = var.pipeline_schedule_enabled
  alarm_email               = var.alarm_email

  kg_graph_id = var.kg_graph_id # infra/neptune_graph.py ensure (ADR-0030); "" = no graph route
  # ADR-0032: the tuned question reader's deployment ARN; "" = reader off (the default)
  reader_model_arn = var.reader_model_arn
  # ADR-0035: investigations on the AG-UI routes; false = the kill switch (env only, no resource)
  investigate_enabled = var.investigate_enabled
  planner_mode        = var.planner_mode # always = the planner on every question, as before 27 Dec 2026
  # ADR-0036: the demand-planning agent over A2A; false = the kill switch (env only, no resource)
  demand_enabled = var.demand_enabled
  # ADR-0038: document ingestion (uploads bucket, Step Functions, EventBridge); false = nothing in ingest.tf exists
  ingest_enabled = var.ingest_enabled
  # ADR-0047: sales data through raw, silver and gold; false = nothing in sales.tf exists
  sales_pipeline_enabled = var.sales_pipeline_enabled
  # ADR-0050: Aurora DSQL for the numbers: off, load (filled, not read) or read
  sales_warehouse = var.sales_warehouse
  # ADR-0049: long investigations (Step Functions) and past cases; false = nothing of long_investigation.tf exists
  long_investigations_enabled = var.long_investigations_enabled
  # ADR-0058: the improvement team's weekly run, and the role its GitHub workflow takes; false = nothing of improvement.tf exists
  improvement_enabled        = var.improvement_enabled
  improvement_github_subject = var.improvement_github_subject
  # ADR-0055: the tickets function; jira_secret_name "" = every ticket goes to the built-in store
  tickets_enabled  = var.tickets_enabled
  jira_secret_name = var.jira_secret_name
  # Bedrock Guardrails on top of the code guards (ADR-0034); the owner applied its bootstrap lines on 17 Dec 2026
  guardrail_enabled = var.guardrail_enabled
  # ADR-0053: the Sales Control Tower; false = only its routes exist, and they say that it is switched off
  control_tower_enabled = var.control_tower_enabled
  # ADR-0048: screen every uploaded document before it is stored; false = nothing in screening.tf exists
  document_screening_enabled = var.document_screening_enabled
  ingest_approved_senders    = var.ingest_approved_senders
  # ADR-0044: prod spends at most $0.30 a day on models, dev $0.20, so $0.50 together
  daily_usd_cap           = 0.3
  secrets_manager_enabled = var.secrets_manager_enabled

  permissions_boundary = "aref-workload-boundary"
  log_retention_days   = 30
}
