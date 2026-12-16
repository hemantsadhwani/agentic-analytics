# The demand-planning agent (release 2, ADR-0036): a second agent, deployed on its own, that the
# sales assistant reaches over the A2A protocol. It opens a forecast review, a demand planner
# signs it off, and the sales assistant reads the result.
#
#   sales assistant (service, AG-UI, chat functions)
#        |  1. POST <pool>/oauth2/token  (client_credentials, the machine client below)
#        |  2. A2A over HTTPS (the HTTP+JSON binding), Authorization: Bearer <agent token>,
#        |     X-User-Authorization: Bearer <the signed-in person's access token>
#        v
#   aref-<env>-demand         front door: function URL (auth NONE), agent card, token checks,
#        |                    the task table, the daily cap
#        |  lambda:InvokeFunction, InvocationType=Event (async)
#        v
#   aref-<env>-demand-worker  the review: warehouse + forecast store from S3, one model, then
#                             writes the result to the task table
#
# One deployable, no new image: both functions run the pipeline image (pipeline.tf), which
# already holds pandas, the forecasting package and FastAPI. Each overrides the image command.
# So dev builds one image and prod runs it by digest, as it does for the pipeline.
#
# Why the function URL has AuthType NONE. The agent card (/.well-known/agent-card.json) must be
# readable by anyone: that is how another agent finds the skills and the sign-in rules. Every
# task call carries an OAuth2 bearer token, and the code checks it (issuer, audience or client
# id, scope, expiry) before it reads or writes anything. AWS_IAM auth would make the caller sign
# with SigV4, which an A2A client outside AWS cannot do.
#
# Who may call, and how. Two kinds of token, both from the existing user pool:
#   * machine tokens: the sales assistant's own client (client_credentials), with the scopes of
#     the resource server below (review.request, review.read, review.sign);
#   * user tokens: a person signed in on the web client; members of the group demand-planner
#     may sign off a review, never one they asked for themselves.
#
# Exists only when the pipeline image exists (local.pipeline_on) and sign-in is on
# (local.auth_on). Otherwise nothing here is created and the sales assistant gets only
# DEMAND_ENABLED=0. The kill switch (var.demand_enabled) is an environment change only: it never
# creates or deletes a resource (infra/plan_guard.py refuses deletes).
#
# Cost when idle: nothing runs. Lambda bills per request and duration, DynamoDB on demand bills
# per request (plus the storage of what it holds, which expires by TTL), Cognito bills a
# machine client per successful token request, not per month. No provisioned concurrency, no
# schedule. Its two error alarms are in observability.tf (about $0.10 a month per metric read).
# Runbook: docs/runbooks/demand_agent.md.

variable "demand_enabled" {
  description = "Kill switch for the demand-planning agent (ADR-0036). false: the sales assistant hides reviews and calls nothing. An environment change only: no resource is created or deleted."
  type        = bool
  default     = true
}

variable "demand_model" {
  description = "Bedrock model the demand worker uses to write a review's words. Gemma 3 12B by default, in region."
  type        = string
  default     = "google.gemma-3-12b-it"
  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9.:-]+$", var.demand_model))
    error_message = "demand_model is a Bedrock foundation-model id such as google.gemma-3-12b-it."
  }
}

variable "demand_daily_cap" {
  description = "Reviews the demand agent accepts per UTC day, from every caller together (the front door counts them in its task table)."
  type        = number
  default     = 40
  validation {
    condition     = var.demand_daily_cap >= 0 && floor(var.demand_daily_cap) == var.demand_daily_cap
    error_message = "demand_daily_cap is a whole number, 0 or more (0 accepts no review)."
  }
}

variable "demand_worker_memory_mb" {
  description = "Demand worker memory. Lambda gives CPU in step with memory: two CPUs up to 3,008 MB, six at 10,240. The worker re-tests its two slow model families in one process per CPU (demand_agent/retest.py), so this number is the review's speed. It bills per second used; nothing runs when idle."
  type        = number
  default     = 3008
  validation {
    condition     = var.demand_worker_memory_mb >= 2048 && var.demand_worker_memory_mb <= 10240 && floor(var.demand_worker_memory_mb) == var.demand_worker_memory_mb
    error_message = "demand_worker_memory_mb is a whole number of MB from 2048 to 10240."
  }
}

locals {
  demand_on       = local.pipeline_on && local.auth_on
  demand_resource = "${local.name}-demand" # the resource server identifier: the scopes' prefix
  demand_scopes = [
    { name = "review.request", description = "Open a forecast review" },
    { name = "review.read", description = "Read a review" },
    { name = "review.sign", description = "Deliver a demand planner's decision" },
  ]
  # "<identifier>/<scope>", as Cognito writes them into a token's scope claim. Built here rather
  # than read from the resource server, so the plan knows them before the server exists.
  demand_scope_ids = [for s in local.demand_scopes : "${local.demand_resource}/${s.name}"]
  demand_token_url = local.auth_on ? "${local.auth_page_url}/oauth2/token" : ""
  # Item actions only: no Scan, no table admin. DynamoDB authorises a transaction
  # (TransactWriteItems) as these per-item actions, so ConditionCheckItem is listed for that.
  demand_item_actions = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem",
  "dynamodb:Query", "dynamodb:ConditionCheckItem"]
  # The front door's URL without its trailing "/" (Terraform gives "https://<id>.lambda-url.<region>.on.aws/").
  # The agent card is then "<url>/.well-known/agent-card.json".
  demand_url = local.demand_on ? trimsuffix(aws_lambda_function_url.demand[0].function_url, "/") : ""

  # Added to the chat environment in api.tf (local.chat_env), so the service, AG-UI and zip chat
  # functions all get it. Off (no pipeline image or no sign-in): DEMAND_ENABLED=0 only.
  #
  # The client secret. It lives in the Terraform state (encrypted S3, read only by the deploy
  # role) and in the functions' environment (encrypted at rest by Lambda). Secrets Manager would
  # be the better home: one place, rotation, and a read that is logged. It is not used here
  # because neither the deploy role nor the workload boundary (infra/bootstrap) grants any
  # secretsmanager action, and this release does not widen either.
  chat_demand_env = local.demand_on ? {
    DEMAND_ENABLED       = var.demand_enabled ? "1" : "0"
    DEMAND_AGENT_URL     = local.demand_url
    DEMAND_TOKEN_URL     = local.demand_token_url
    DEMAND_CLIENT_ID     = aws_cognito_user_pool_client.sales_assistant[0].id
    DEMAND_CLIENT_SECRET = sensitive(aws_cognito_user_pool_client.sales_assistant[0].client_secret)
    DEMAND_RESOURCE      = local.demand_resource
  } : { DEMAND_ENABLED = "0" }

  # The two HTTP routes the sales assistant serves for reviews (the service's own handlers).
  # Public: the list and one review, read-only. Signed in: ask for one, list and read your own,
  # and a demand planner's decision. Same integration as every other /api route.
  demand_public_routes = local.demand_on ? toset([
    "GET /api/reviews",
    "GET /api/reviews/{id}",
  ]) : toset([])
  demand_signed_in_routes = local.demand_on ? toset([
    "POST /api/me/reviews",
    "GET /api/me/reviews",
    "GET /api/me/reviews/{id}",
    "POST /api/me/reviews/{id}/decision",
  ]) : toset([])
}

# --- the task table ----------------------------------------------------------------------------

# One table for the agent's tasks and its daily counter. pk/sk strings, items expire by `ttl`.
# On demand: no request, no charge. The same settings as the app's other tables (web.tf).
resource "aws_dynamodb_table" "demand_tasks" {
  count        = local.demand_on ? 1 : 0
  name         = "${local.name}-demand-tasks"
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
  point_in_time_recovery { enabled = true } # restore to any second of the last 35 days
}

# --- sign-in between the agents (the existing pool; its tier stays LITE) --------------------------

# The scopes a token for the demand agent can carry. A scope says what the caller may do; the
# code checks it on every task call.
resource "aws_cognito_resource_server" "demand" {
  count        = local.demand_on ? 1 : 0
  user_pool_id = aws_cognito_user_pool.users[0].id
  identifier   = local.demand_resource
  name         = "Demand-planning agent"
  dynamic "scope" {
    for_each = local.demand_scopes
    content {
      scope_name        = scope.value.name
      scope_description = scope.value.description
    }
  }
}

# The sales assistant's own identity: a confidential client (it has a secret, kept on the
# server side only) that may get tokens with client_credentials and nothing else. No person
# signs in through it. Tokens last 60 minutes; the caller caches one and asks again near expiry.
resource "aws_cognito_user_pool_client" "sales_assistant" {
  count                                = local.demand_on ? 1 : 0
  name                                 = "${local.name}-sales-assistant"
  user_pool_id                         = aws_cognito_user_pool.users[0].id
  generate_secret                      = true
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["client_credentials"]
  allowed_oauth_scopes                 = local.demand_scope_ids
  # Only the refresh flow is named: Cognito always allows it, and naming it alone turns the
  # password and SRP sign-in flows off. client_credentials issues no refresh token.
  explicit_auth_flows           = ["ALLOW_REFRESH_TOKEN_AUTH"]
  prevent_user_existence_errors = "ENABLED"
  enable_token_revocation       = true
  access_token_validity         = 60

  token_validity_units {
    access_token = "minutes"
  }

  depends_on = [aws_cognito_resource_server.demand] # a client may name a scope only once it exists
}

# Members get the "demand_planner" role from their token's groups (like "approver", auth.tf).
resource "aws_cognito_user_group" "demand_planner" {
  count        = local.demand_on ? 1 : 0
  name         = "demand-planner"
  user_pool_id = aws_cognito_user_pool.users[0].id
  description  = "May sign off a forecast review. Never the person who asked for it."
}

# --- the front door ------------------------------------------------------------------------------

resource "aws_cloudwatch_log_group" "demand" {
  count             = local.demand_on ? 1 : 0
  name              = "/aws/lambda/${local.name}-demand"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "demand" {
  count                = local.demand_on ? 1 : 0
  name                 = "${local.name}-demand"
  assume_role_policy   = data.aws_iam_policy_document.lambda_assume.json
  permissions_boundary = local.boundary_arn
}

# jsonencode, not a policy-document data source: the worker gets a new image on most deploys,
# and a data source naming it would be read only at apply, showing this policy as changed each
# time (web.tf, chat_web, says the same). Here every value is known at plan.
resource "aws_iam_role_policy" "demand" {
  count = local.demand_on ? 1 : 0
  name  = "least-privilege"
  role  = aws_iam_role.demand[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "TaskTableItems", Effect = "Allow", Action = local.demand_item_actions,
      Resource = aws_dynamodb_table.demand_tasks[0].arn },
      { Sid = "StartTheWorker", Effect = "Allow", Action = "lambda:InvokeFunction",
      Resource = aws_lambda_function.demand_worker[0].arn },
      { Sid = "Logs", Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"],
      Resource = "${aws_cloudwatch_log_group.demand[0].arn}:*" },
    ]
  })
}

resource "aws_lambda_function" "demand" {
  count         = local.demand_on ? 1 : 0
  function_name = "${local.name}-demand"
  role          = aws_iam_role.demand[0].arn
  package_type  = "Image"
  image_uri     = local.pipeline_image        # the pipeline's image: same tag in dev, same digest in prod
  architectures = [var.pipeline_architecture] # arm64; it must match the image, so it follows the pipeline's setting
  image_config { command = ["demand_agent.lambda_front.handler"] }
  memory_size = 1024
  timeout     = 30
  environment {
    # Not its own URL: that would be a cycle (the URL needs the function). The code reads its
    # public address from each request's host.
    # + local.observability_env (observability.tf: AR_ENV, and tracing and metrics unless off)
    variables = merge({
      DEMAND_TABLE           = aws_dynamodb_table.demand_tasks[0].name
      DEMAND_WORKER_FUNCTION = aws_lambda_function.demand_worker[0].function_name
      AUTH_ISSUER            = local.auth_issuer
      AUTH_CLIENT_ID         = local.auth_client                                  # user tokens come from the web client
      DEMAND_AGENT_CLIENT_ID = aws_cognito_user_pool_client.sales_assistant[0].id # agent tokens
      DEMAND_RESOURCE        = local.demand_resource
      DEMAND_TOKEN_URL       = local.demand_token_url
      DEMAND_DAILY_CAP       = tostring(var.demand_daily_cap)
      PYTHONIOENCODING       = "utf-8"
    }, local.observability_env)
  }
  depends_on = [aws_cloudwatch_log_group.demand, aws_iam_role_policy.demand,
  aws_ecr_repository_policy.pipeline, aws_iam_role_policy.demand_pull_shared]
}

resource "aws_lambda_function_url" "demand" {
  count              = local.demand_on ? 1 : 0
  function_name      = aws_lambda_function.demand[0].function_name
  authorization_type = "NONE" # the card is public; the code checks the bearer token on every task call
}

# The same two permissions as the AG-UI URL (agui.tf says why): this one for the URL; the
# URL-only lambda:InvokeFunction statement is added after the apply by
# infra/function_url_access.py, because the pinned provider cannot set its condition.
resource "aws_lambda_permission" "demand_url" {
  count                  = local.demand_on ? 1 : 0
  statement_id           = "FunctionURLAllowPublicAccess"
  action                 = "lambda:InvokeFunctionUrl"
  function_name          = aws_lambda_function.demand[0].function_name
  principal              = "*"
  function_url_auth_type = "NONE"
}

# --- the worker ----------------------------------------------------------------------------------

resource "aws_cloudwatch_log_group" "demand_worker" {
  count             = local.demand_on ? 1 : 0
  name              = "/aws/lambda/${local.name}-demand-worker"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "demand_worker" {
  count                = local.demand_on ? 1 : 0
  name                 = "${local.name}-demand-worker"
  assume_role_policy   = data.aws_iam_policy_document.lambda_assume.json
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "demand_worker" {
  count = local.demand_on ? 1 : 0
  name  = "least-privilege"
  role  = aws_iam_role.demand_worker[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "ReadWarehouseAndForecastStore", Effect = "Allow", Action = "s3:GetObject",
        Resource = ["${aws_s3_bucket.artifacts.arn}/${var.data_key}",
      "${aws_s3_bucket.artifacts.arn}/${local.forecast_key}"] },
      # a missing object is then 404, not 403 (the pipeline role does the same)
      { Sid = "TellMissingFromDenied", Effect = "Allow", Action = "s3:ListBucket",
      Resource = aws_s3_bucket.artifacts.arn },
      { Sid = "TaskTableItems", Effect = "Allow", Action = local.demand_item_actions,
      Resource = aws_dynamodb_table.demand_tasks[0].arn },
      { Sid = "OneModelInRegion", Effect = "Allow", Action = "bedrock:InvokeModel", # Converse is authorised as InvokeModel
      Resource = "arn:aws:bedrock:${local.region}::foundation-model/${var.demand_model}" },
      { Sid = "Logs", Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"],
      Resource = "${aws_cloudwatch_log_group.demand_worker[0].arn}:*" },
    ]
  })
}

resource "aws_lambda_function" "demand_worker" {
  count         = local.demand_on ? 1 : 0
  function_name = "${local.name}-demand-worker"
  role          = aws_iam_role.demand_worker[0].arn
  package_type  = "Image"
  image_uri     = local.pipeline_image
  architectures = [var.pipeline_architecture]
  image_config { command = ["demand_agent.worker.handler"] }
  memory_size = var.demand_worker_memory_mb # two CPUs: the re-test runs in two processes
  timeout     = 600
  ephemeral_storage { size = 1024 } # /tmp: the warehouse copy and the forecast store
  environment {
    # + local.observability_env (observability.tf: AR_ENV, and tracing and metrics unless off)
    variables = merge({
      DEMAND_TABLE     = aws_dynamodb_table.demand_tasks[0].name
      ARTIFACTS_BUCKET = aws_s3_bucket.artifacts.id
      DATA_KEY         = var.data_key
      FORECAST_KEY     = local.forecast_key
      DEMAND_MODEL     = var.demand_model
      WORK_DIR         = "/tmp/demand"
      PYTHONIOENCODING = "utf-8"
    }, local.observability_env)
  }
  depends_on = [aws_cloudwatch_log_group.demand_worker, aws_iam_role_policy.demand_worker,
  aws_ecr_repository_policy.pipeline, aws_iam_role_policy.demand_worker_pull_shared]
}

# AWS would retry a failed async call twice. The worker does its own single retry and writes
# the task's final status, so AWS retries none: a second run would only repeat the first.
resource "aws_lambda_function_event_invoke_config" "demand_worker" {
  count                  = local.demand_on ? 1 : 0
  function_name          = aws_lambda_function.demand_worker[0].function_name
  maximum_retry_attempts = 0
}

# --- prod runs dev's image -------------------------------------------------------------------------

# The role side of the pull, as pipeline.tf gives the pipeline role (pipeline_pull_shared).
# The repository side needs no change: dev's repository policy lets aref-dev-* and aref-prod-*
# functions pull (data.aws_iam_policy_document.ecr_pull), and both new names match.
resource "aws_iam_role_policy" "demand_pull_shared" {
  count = local.demand_on && local.shared_image_repo_arn != "" ? 1 : 0
  name  = "pull-the-shared-image"
  role  = aws_iam_role.demand[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Sid = "PullTheImageDevBuilt", Effect = "Allow",
      Action = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"],
    Resource = local.shared_image_repo_arn }]
  })
}

resource "aws_iam_role_policy" "demand_worker_pull_shared" {
  count = local.demand_on && local.shared_image_repo_arn != "" ? 1 : 0
  name  = "pull-the-shared-image"
  role  = aws_iam_role.demand_worker[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Sid = "PullTheImageDevBuilt", Effect = "Allow",
      Action = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"],
    Resource = local.shared_image_repo_arn }]
  })
}

# --- the sales assistant's review routes -----------------------------------------------------------

# Every /api route is declared on API Gateway (there is no catch-all), so each new path is
# added here. CloudFront needs nothing: its /api/* behaviour already sends them to API Gateway.
resource "aws_apigatewayv2_route" "demand_public" {
  for_each  = local.demand_public_routes
  api_id    = aws_apigatewayv2_api.api.id
  route_key = each.value
  target    = "integrations/${aws_apigatewayv2_integration.chat.id}"
}

# The JWT authorizer runs first, as for the other /api/me/ routes (web.tf).
resource "aws_apigatewayv2_route" "demand_signed_in" {
  for_each           = local.demand_signed_in_routes
  api_id             = aws_apigatewayv2_api.api.id
  route_key          = each.value
  target             = "integrations/${aws_apigatewayv2_integration.chat.id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.jwt[0].id
}

# --- outputs (the deploy steps and the smoke test read them) -----------------------------------------

output "demand_enabled" {
  value = local.demand_on && var.demand_enabled
}

output "demand_agent_url" {
  description = "The demand agent's function URL, without the trailing slash. \"\" when the agent does not exist."
  value       = local.demand_url
}

output "demand_agent_card_url" {
  description = "Its public agent card. \"\" when the agent does not exist."
  value       = local.demand_on ? "${local.demand_url}/.well-known/agent-card.json" : ""
}

output "demand_function" {
  description = "The front door (function URL). The deploy runs infra/function_url_access.py ensure on it."
  value       = local.demand_on ? aws_lambda_function.demand[0].function_name : ""
}

output "demand_worker_function" {
  value = local.demand_on ? aws_lambda_function.demand_worker[0].function_name : ""
}

output "demand_table" {
  value = local.demand_on ? aws_dynamodb_table.demand_tasks[0].name : ""
}

output "demand_planner_group" {
  value = local.demand_on ? aws_cognito_user_group.demand_planner[0].name : ""
}
