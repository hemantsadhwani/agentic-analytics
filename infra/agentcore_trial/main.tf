# The demand agent on AgentCore Runtime and on Lambda, side by side: the trial of ADR-0051.
#
#   eval/agentcore_trial.py --two tokens--> AgentCore Runtime (one container: door and worker)
#                           --two tokens--> Lambda front door --> Lambda worker     (as dev runs it)
#          both: the same image, the same data files of dev (read only), a task table each
#
# A root of its own, with state on the laptop: made, measured, destroyed. It has its own sign-in pool and
# changes nothing of dev or prod. The product pins the AWS provider at 5.x, which has no AgentCore.
#
# Two applies: the first makes the repository and the build; the second, with image_tag, makes the runtimes.
terraform {
  required_version = ">= 1.9"
  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 6.68" }
    archive = { source = "hashicorp/archive", version = "~> 2.7" }
  }
}

variable "aws_profile" {
  type    = string
  default = "agentic"
}

variable "image_tag" {
  description = "The tag that CodeBuild pushed. Empty: no runtime yet."
  type        = string
  default     = ""
}

provider "aws" {
  region  = "ap-south-1"
  profile = var.aws_profile
  default_tags {
    tags = { project = "agentic", app = "agentic-ref", env = "agentcore-trial", managed_by = "terraform" }
  }
}

data "aws_caller_identity" "this" {}
data "aws_region" "this" {}
data "aws_lambda_function" "dev_worker" { function_name = "aref-dev-demand-worker" }

locals {
  name       = "aref-trial-demand"
  account_id = data.aws_caller_identity.this.account_id
  region     = data.aws_region.this.region
  on         = var.image_tag == "" ? 0 : 1
  image      = "${aws_ecr_repository.agent.repository_url}:${var.image_tag}"
  model      = "google.gemma-3-12b-it"
  artifacts  = "arn:aws:s3:::aref-dev-artifacts-${local.account_id}"
  data_key   = "data/adventureworks.sqlite"
  store_key  = "forecast/forecast_store.sqlite"
  places     = toset(["agentcore", "lambda"])

  # What the agent needs, wherever it runs. Each place has its own table.
  agent_env = { for place in local.places : place => {
    DEMAND_TABLE           = aws_dynamodb_table.tasks[place].name
    AUTH_ISSUER            = "https://cognito-idp.${local.region}.amazonaws.com/${aws_cognito_user_pool.trial.id}"
    AUTH_CLIENT_ID         = aws_cognito_user_pool_client.person.id
    DEMAND_AGENT_CLIENT_ID = aws_cognito_user_pool_client.agent.id
    DEMAND_RESOURCE        = local.name
    DEMAND_TOKEN_URL       = local.token_url
    DEMAND_DAILY_CAP       = "100"
    ARTIFACTS_BUCKET       = "aref-dev-artifacts-${local.account_id}"
    DATA_KEY               = local.data_key
    FORECAST_KEY           = local.store_key
    DEMAND_MODEL           = local.model
    WORK_DIR               = "/tmp/demand"
    PYTHONIOENCODING       = "utf-8"
  } }

  # What a review may do: read two files, its own table, one model.
  review_rights = { for place in local.places : place => [
    { Sid = "ReadSalesAndForecasts", Effect = "Allow", Action = ["s3:GetObject"],
    Resource = ["${local.artifacts}/${local.data_key}", "${local.artifacts}/${local.store_key}"] },
    { Sid = "TellMissingFromDenied", Effect = "Allow", Action = ["s3:ListBucket"], Resource = [local.artifacts] },
    { Sid    = "TaskTableItems", Effect = "Allow",
      Action = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Query", "dynamodb:ConditionCheckItem"],
    Resource = [aws_dynamodb_table.tasks[place].arn] },
    { Sid = "OneModel", Effect = "Allow", Action = ["bedrock:InvokeModel"],
    Resource = ["arn:aws:bedrock:${local.region}::foundation-model/${local.model}"] },
  ] }
}

resource "aws_dynamodb_table" "tasks" {
  for_each     = local.places
  name         = "${local.name}-${each.key}"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"
  attribute {
    name = "pk"
    type = "S"
  }
  attribute {
    name = "sk"
    type = "S"
  }
  ttl {
    attribute_name = "ttl"
    enabled        = true
  }
}

output "trial" {
  value = {
    agentcore_arn = one(aws_bedrockagentcore_agent_runtime.agent[*].agent_runtime_arn)
    agentcore_id  = one(aws_bedrockagentcore_agent_runtime.agent[*].agent_runtime_id)
    lambda_url    = one(aws_lambda_function_url.front[*].function_url)
    front         = "${local.name}-front"
    worker        = "${local.name}-worker"
    user_pool     = aws_cognito_user_pool.trial.id
    person_client = aws_cognito_user_pool_client.person.id
    agent_client  = aws_cognito_user_pool_client.agent.id
    token_url     = local.token_url
    resource      = local.name
    build_project = aws_codebuild_project.image.name
  }
}
