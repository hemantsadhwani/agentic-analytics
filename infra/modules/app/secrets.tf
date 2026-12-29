# The sales assistant's client secret (demand.tf) in AWS Secrets Manager.
#
#   off (the default)  the functions carry the secret itself in their environment, as before
#   on                 they carry only its ARN and read it when they first need it
#                      (agentic_reporting/core/secret_store.py)
#
# What on gives: whoever may read a function's settings no longer sees the secret, and CloudTrail
# logs every read. What it does not give: the value is still in the Terraform state (encrypted S3),
# because Cognito makes it and Terraform reads it there.
#
# Cost: $0.40 a month for the secret. The deploy role and the workload boundary need new rights
# first (infra/bootstrap, applied by the owner), so it is switched on after that.

variable "secrets_manager_enabled" {
  description = "Keep the sales assistant's client secret in Secrets Manager. Needs the bootstrap rights first (secrets_policy.json.tftpl)."
  type        = bool
  default     = false
}

locals {
  secret_on = var.secrets_manager_enabled && local.demand_on
  demand_secret_env = local.secret_on ? {
    DEMAND_CLIENT_SECRET_ID = aws_secretsmanager_secret.sales_assistant[0].arn
    } : {
    DEMAND_CLIENT_SECRET = local.demand_on ? sensitive(aws_cognito_user_pool_client.sales_assistant[0].client_secret) : ""
  }
}

resource "aws_secretsmanager_secret" "sales_assistant" {
  count                   = local.secret_on ? 1 : 0
  name                    = "${local.name}-sales-assistant-client"
  description             = "OAuth client secret the sales assistant uses to call the demand agent."
  kms_key_id              = local.own_key_arn # null: the key AWS manages (capacity.tf)
  recovery_window_in_days = var.force_destroy ? 0 : 7
}

resource "aws_secretsmanager_secret_version" "sales_assistant" {
  count         = local.secret_on ? 1 : 0
  secret_id     = aws_secretsmanager_secret.sales_assistant[0].id
  secret_string = aws_cognito_user_pool_client.sales_assistant[0].client_secret
}

resource "aws_iam_role_policy" "chat_secret" {
  count = local.secret_on ? 1 : 0
  name  = "sales-assistant-secret"
  role  = aws_iam_role.chat.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Sid = "ReadOneSecret", Effect = "Allow", Action = "secretsmanager:GetSecretValue",
    Resource = aws_secretsmanager_secret.sales_assistant[0].arn }]
  })
}
