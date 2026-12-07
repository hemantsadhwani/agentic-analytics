# The Fargate service: one arm64 task, the same image the Lambda runs, the dev environment's state.
resource "random_password" "origin" {
  length  = 40
  special = false
}

# The CloudFront-to-origin secret lives in Secrets Manager; ECS injects it as ORIGIN_SECRET at
# start. It never appears in the task definition, the image or Terraform outputs.
resource "aws_secretsmanager_secret" "origin" {
  name                    = "${local.name}/origin-secret"
  recovery_window_in_days = 0 # this stack is destroyed after the evidence run
}

resource "aws_secretsmanager_secret_version" "origin" {
  secret_id     = aws_secretsmanager_secret.origin.id
  secret_string = random_password.origin.result
}

# Its own daily budget counter (the chat core's guard), so this runtime cannot spend dev's.
resource "aws_dynamodb_table" "budget" {
  name         = "${local.name}-budget"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "day"
  attribute {
    name = "day"
    type = "S"
  }
  ttl {
    attribute_name = "expires"
    enabled        = true
  }
}

resource "aws_cloudwatch_log_group" "service" {
  name              = "/ecs/${local.name}"
  retention_in_days = 7
}

data "aws_iam_policy_document" "ecs_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

# Execution role: what ECS itself needs to START the task (pull the image, write logs, read the secret).
resource "aws_iam_role" "execution" {
  name               = "${local.name}-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

data "aws_iam_policy_document" "execution" {
  statement {
    sid       = "EcrLogin"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }
  statement {
    sid       = "PullThisImage"
    actions   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"]
    resources = [aws_ecr_repository.service.arn]
  }
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.service.arn}:*"]
  }
  statement {
    sid       = "TheOriginSecret"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.origin.arn]
  }
}

resource "aws_iam_role_policy" "execution" {
  name   = "least-privilege"
  role   = aws_iam_role.execution.id
  policy = data.aws_iam_policy_document.execution.json
}

# Task role: what the SERVICE may do. The same rights as the dev chat Lambda's role, no more.
resource "aws_iam_role" "task" {
  name               = "${local.name}-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

data "aws_iam_policy_document" "task" {
  statement {
    sid     = "BedrockTwoModelsInRegion"
    actions = ["bedrock:InvokeModel"] # the Converse API is authorised as InvokeModel
    resources = [
      "arn:aws:bedrock:${var.region}::foundation-model/${var.chat_model}",
      "arn:aws:bedrock:${var.region}::foundation-model/${var.embed_model}",
    ]
  }
  statement {
    sid       = "OwnBudgetCounter"
    actions   = ["dynamodb:UpdateItem", "dynamodb:GetItem"]
    resources = [aws_dynamodb_table.budget.arn]
  }
  statement {
    sid = "DevStateTable" # threads, memory, rate limit, report rows (ADR-0020, 0025)
    actions = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Query",
    "dynamodb:DeleteItem"]
    resources = ["arn:aws:dynamodb:${var.region}:${local.account_id}:table/${local.dev_state}"]
  }
  statement {
    sid = "DevCheckpoints" # what DynamoDBSaver calls (ADR-0024)
    actions = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:Query", "dynamodb:BatchGetItem",
    "dynamodb:BatchWriteItem"]
    resources = ["arn:aws:dynamodb:${var.region}:${local.account_id}:table/${local.dev_checkpoints}"]
  }
  statement {
    sid       = "DevReportPages"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = ["arn:aws:s3:::${local.dev_artifacts}/${local.web_prefix}/*"]
  }
  statement {
    sid       = "DevForecastStore"
    actions   = ["s3:GetObject"]
    resources = ["arn:aws:s3:::${local.dev_artifacts}/${local.forecast_key}"]
  }
  statement {
    sid       = "TellMissingFromDenied"
    actions   = ["s3:ListBucket"]
    resources = ["arn:aws:s3:::${local.dev_artifacts}"]
  }
  statement {
    sid       = "StartDevReportRuns" # async: AWS answers 202 at once
    actions   = ["lambda:InvokeFunction"]
    resources = ["arn:aws:lambda:${var.region}:${local.account_id}:function:${local.dev_report_fn}"]
  }
}

resource "aws_iam_role_policy" "task" {
  name   = "least-privilege"
  role   = aws_iam_role.task.id
  policy = data.aws_iam_policy_document.task.json
}

resource "aws_ecs_cluster" "this" {
  name = local.name
  setting {
    name  = "containerInsights"
    value = "disabled" # CloudWatch metrics per task cost extra; the ALB metrics are enough here
  }
}

resource "aws_ecs_task_definition" "service" {
  count                    = var.image_tag == "" ? 0 : 1
  family                   = local.name
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "ARM64"
  }
  ephemeral_storage { size_in_gib = 21 } # the minimum; /tmp holds the warehouse copy and the index

  container_definitions = jsonencode([{
    name         = "service"
    image        = local.image
    essential    = true
    portMappings = [{ containerPort = 8080, protocol = "tcp" }]
    # The same settings as the dev chat Lambda (infra/modules/app/api.tf, web.tf), except its own
    # budget table. The image's CMD runs uvicorn; on ECS the Lambda Web Adapter never starts.
    environment = [for k, v in {
      DEMO_ENABLED           = "true"
      LLM_PROVIDER           = "bedrock-converse"
      LLM_MODEL              = var.chat_model
      EMBEDDER               = "titan"
      AWS_REGION             = var.region
      BUDGET_TABLE           = aws_dynamodb_table.budget.name
      DAILY_CALL_CAP         = tostring(var.daily_call_cap)
      DAILY_USD_CAP          = tostring(var.daily_usd_cap)
      ARTIFACTS_BUCKET       = local.dev_artifacts
      FORECAST_KEY           = local.forecast_key
      FORECAST_CHECK_SECONDS = "300"
      STATE_TABLE            = local.dev_state
      RATE_LIMIT             = "dynamodb://${local.dev_state}"
      CHECKPOINT_TABLE       = local.dev_checkpoints
      BLOB_STORE             = "s3://${local.dev_artifacts}/${local.web_prefix}"
      REPORT_FUNCTION        = local.dev_report_fn
      REPORT_FOUR_EYES       = "1"
      AUTH_ISSUER            = var.auth_issuer
      AUTH_CLIENT_ID         = var.auth_client_id
      ANTHROPIC_API_KEY      = ""
    } : { name = k, value = v }]
    secrets = [{ name = "ORIGIN_SECRET", valueFrom = aws_secretsmanager_secret.origin.arn }]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.service.name
        awslogs-region        = var.region
        awslogs-stream-prefix = "service"
      }
    }
    readonlyRootFilesystem = false # the service writes only /tmp, but /tmp is on the root filesystem
  }])

  depends_on = [aws_secretsmanager_secret_version.origin]
}

resource "aws_ecs_service" "service" {
  count                             = var.image_tag == "" ? 0 : 1
  name                              = local.name
  cluster                           = aws_ecs_cluster.this.id
  task_definition                   = aws_ecs_task_definition.service[0].arn
  desired_count                     = var.desired_count
  launch_type                       = "FARGATE"
  health_check_grace_period_seconds = 60
  enable_execute_command            = false

  network_configuration {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.task.id]
    assign_public_ip = true # no NAT gateway: see network.tf
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.service.arn
    container_name   = "service"
    container_port   = 8080
  }

  deployment_circuit_breaker {
    enable   = true # a task that never turns healthy rolls the deploy back on its own
    rollback = true
  }

  depends_on = [aws_lb_listener.http, aws_iam_role_policy.task]
}
