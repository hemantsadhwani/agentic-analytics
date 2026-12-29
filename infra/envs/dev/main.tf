# The dev environment: the app module with dev settings, in Mumbai (ap-south-1). ADR-0023.
#
#   browser -> CloudFront ─┬─ /*      -> S3 (site; private, read through origin access control;
#                          │             strict CSP; /chat etc. served index.html: ADR-0031)
#                          ├─ /api/agui, /api/me/agui -> Lambda function URL, streaming (aref-dev-agui)
#                          └─ /api/*  -> API Gateway HTTP API (throttled) -> Lambda chat
#                                          -> Bedrock (Gemma 3 12B, Titan embeddings; in-region)
#                                          -> DynamoDB (daily budget)
#                                          -> S3 artifacts (forecast/forecast_store.sqlite)
#
# Nothing runs when nobody asks: no servers, no NAT, no load balancer.
#
# State: in S3 (the bucket infra/bootstrap made), key aref/dev/terraform.tfstate, with a lock
# file next to it (use_lockfile), so two people, or a person and CI, never apply at once.
# The bucket name holds the account id, so it is not written here; give it at init:
#   terraform -chdir=infra/envs/dev init -backend-config="bucket=aref-tfstate-<account>"
# Applied by .github/workflows/deploy.yml on every push to main (ADR-0026), or by hand
# (docs/runbooks/dev_deploy.md, docs/runbooks/prod_and_deploys.md).
terraform {
  required_version = ">= 1.11" # use_lockfile: S3-native state locking, generally available in 1.11

  backend "s3" {
    key          = "aref/dev/terraform.tfstate"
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
      env        = "dev"
      managed_by = "terraform"
    }
  }
}

module "app" {
  source          = "../../modules/app"
  name            = "aref-dev"
  chat_lambda_zip = abspath("${path.module}/../../build/chat_lambda.zip")
  force_destroy   = true # dev is applied, checked and destroyed; destroy must not stop on objects
  api_enabled     = var.api_enabled
  auth_enabled    = var.auth_enabled

  google_client_id     = var.google_client_id # "Continue with Google" (ADR-0028)
  google_client_secret = var.google_client_secret

  release                   = var.release # on every model call's span (ADR-0057)
  pipeline_image_tag        = var.pipeline_image_tag
  service_image_tag         = var.service_image_tag # the agent service image (ADR-0029); "" = the zip
  agui_origin_host          = var.agui_origin_host  # the AG-UI stream's URL host, from this stack's output (ADR-0031)
  pipeline_schedule_enabled = var.pipeline_schedule_enabled
  alarm_email               = var.alarm_email
  mcp_lambda_enabled        = var.mcp_lambda_enabled

  mlflow_app_enabled  = var.mlflow_app_enabled
  mlflow_tracking_arn = var.mlflow_tracking_arn

  # ADR-0026: every role wears the boundary; dev builds the one image prod also runs, lets
  # prod's functions pull it, and keeps every image tagged release-* (prod may run it).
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
  # ADR-0044: dev spends at most $0.20 a day on models, prod $0.30, so $0.50 together
  daily_usd_cap           = 0.2
  secrets_manager_enabled = var.secrets_manager_enabled

  permissions_boundary = "aref-workload-boundary"
  ecr_pull_extra_names = ["aref-prod"]
  ecr_keep_tag_prefix  = "release-"
}
