# The agent service on Lambda (ADR-0029): the FastAPI image, beside the zip chat Lambda.
#
#   CodeBuild (ARM) -- builds infra/service/Dockerfile from build/service_source.zip --> ECR
#   API Gateway integration "chat" --> the service function (when it exists), else the zip one
#
# One image, made once in dev, run by dev and by prod (pinned by digest), like the pipeline image.
# The same image runs on ECS Fargate (infra/service_evidence). On Lambda, the Lambda Web Adapter
# (in the image) turns each invocation into an HTTP request to uvicorn on :8080.
#
# Chicken and egg, as with the pipeline: the function needs an image, the image needs the
# repository and the build project. So the function exists only when service_image_tag (dev) or
# service_image_uri (prod) is set; until then the API keeps calling the zip function.
#
# The zip chat function is kept, not deleted: switching back is one variable, and a deploy never
# deletes (infra/plan_guard.py). Both functions wear the same role: the same rights, no more.

locals {
  service_build = var.pipeline_build_enabled # dev builds both images; prod builds neither
  service_on    = var.service_image_uri != "" || (local.service_build && var.service_image_tag != "")
  service_image = (var.service_image_uri != "" ? var.service_image_uri
  : "${try(aws_ecr_repository.service[0].repository_url, "")}:${var.service_image_tag}")
  # Prod runs dev's image: the repository it lives in, as an ARN (for the role-side pull right).
  service_shared_parts = (var.service_image_uri != ""
    ? regex("^([0-9]{12})[.]dkr[.]ecr[.]([a-z0-9-]+)[.]amazonaws[.]com/([a-z0-9._/-]+)[@:]", var.service_image_uri)
  : [])
  service_shared_repo_arn = (length(local.service_shared_parts) == 3
    ? "arn:aws:ecr:${local.service_shared_parts[1]}:${local.service_shared_parts[0]}:repository/${local.service_shared_parts[2]}"
  : "")
  # The function API Gateway calls for every /api route.
  api_function_invoke_arn = local.service_on ? aws_lambda_function.service[0].invoke_arn : aws_lambda_function.chat.invoke_arn
}

# --- ECR and CodeBuild (dev only) -------------------------------------------------------------
resource "aws_ecr_repository" "service" {
  count                = local.service_build ? 1 : 0
  name                 = "${local.name}-service"
  image_tag_mutability = "MUTABLE" # release-<sha7> is added to an image after dev's smoke test
  force_delete         = var.force_destroy
  image_scanning_configuration { scan_on_push = true }
}

resource "aws_ecr_lifecycle_policy" "service" {
  count      = local.service_build ? 1 : 0
  repository = aws_ecr_repository.service[0].name
  policy     = local.ecr_lifecycle # released images are kept: prod may run any of them
}

resource "aws_ecr_repository_policy" "service" {
  count      = local.service_build ? 1 : 0
  repository = aws_ecr_repository.service[0].name
  policy     = data.aws_iam_policy_document.ecr_pull.json # this env's functions, and prod's
}

resource "aws_cloudwatch_log_group" "service_codebuild" {
  count             = local.service_build ? 1 : 0
  name              = "/aws/codebuild/${local.name}-service-image"
  retention_in_days = var.log_retention_days
}

# The pipeline's build role, given the rights for this second project too.
resource "aws_iam_role_policy" "service_codebuild" {
  count = local.service_build ? 1 : 0
  name  = "service-image"
  role  = aws_iam_role.codebuild[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "Logs", Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"],
      Resource = "${aws_cloudwatch_log_group.service_codebuild[0].arn}:*" },
      { Sid = "PushToTheServiceRepository", Effect = "Allow",
        Action = ["ecr:BatchCheckLayerAvailability", "ecr:InitiateLayerUpload", "ecr:UploadLayerPart",
          "ecr:CompleteLayerUpload", "ecr:PutImage", "ecr:BatchGetImage",
        "ecr:GetDownloadUrlForLayer"],
      Resource = aws_ecr_repository.service[0].arn },
    ]
  })
}

resource "aws_codebuild_project" "service_image" {
  count         = local.service_build ? 1 : 0
  name          = "${local.name}-service-image"
  description   = "Builds infra/service/Dockerfile (the agent service), smoke-tests it, pushes it to ECR."
  service_role  = aws_iam_role.codebuild[0].arn
  build_timeout = 30 # minutes

  source {
    type      = "S3"
    location  = "${aws_s3_bucket.artifacts.id}/build/service_source.zip"
    buildspec = "buildspec.yml" # at the zip's root (infra/package_service_source.py)
  }

  artifacts { type = "NO_ARTIFACTS" }

  environment {
    type            = local.build_machine
    compute_type    = var.codebuild_compute_type
    image           = local.build_image
    privileged_mode = true # docker build needs it
    environment_variable {
      name  = "REPO_URI"
      value = aws_ecr_repository.service[0].repository_url
    }
    environment_variable {
      name  = "IMAGE_TAG"
      value = "unset" # deploy.yml passes the content tag per build
    }
  }

  logs_config {
    cloudwatch_logs { group_name = aws_cloudwatch_log_group.service_codebuild[0].name }
  }

  depends_on = [aws_iam_role_policy.codebuild, aws_iam_role_policy.service_codebuild]
}

# --- the service function --------------------------------------------------------------------------
resource "aws_cloudwatch_log_group" "service" {
  count             = local.service_on ? 1 : 0
  name              = "/aws/lambda/${local.name}-service"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role_policy" "service_logs" {
  count = local.service_on ? 1 : 0
  name  = "service-logs"
  role  = aws_iam_role.chat.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Sid = "Logs", Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"],
    Resource = "${aws_cloudwatch_log_group.service[0].arn}:*" }]
  })
}

# Same role, same settings and same environment as the zip chat function (api.tf); only the
# package differs. The image's own ENV sets the adapter (port 8080, readiness on /healthz).
resource "aws_lambda_function" "service" {
  count                          = local.service_on ? 1 : 0
  function_name                  = "${local.name}-service"
  role                           = aws_iam_role.chat.arn
  package_type                   = "Image"
  image_uri                      = local.service_image
  architectures                  = ["arm64"]
  memory_size                    = var.chat_memory_mb
  timeout                        = 29 # API Gateway's own limit is 30 s
  reserved_concurrent_executions = var.lambda_concurrency
  ephemeral_storage { size = 1024 } # /tmp: the warehouse copy, the index, the forecast store
  environment {
    variables = local.chat_env
  }
  depends_on = [aws_cloudwatch_log_group.service, aws_iam_role_policy.service_logs,
    aws_iam_role_policy.chat, aws_iam_role_policy.chat_docs_index, aws_ecr_repository_policy.service,
  aws_iam_role_policy.service_pull_shared]
}

# Prod's service runs dev's image, as prod's pipeline does (pipeline.tf, pipeline_pull_shared):
# the role side of the pull right; dev's repository policy also names prod (ecr_pull_extra_names).
resource "aws_iam_role_policy" "service_pull_shared" {
  count = local.service_shared_repo_arn != "" ? 1 : 0
  name  = "pull-the-shared-service-image"
  role  = aws_iam_role.chat.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid      = "PullTheImageDevBuilt"
      Effect   = "Allow"
      Action   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"]
      Resource = local.service_shared_repo_arn
    }]
  })
}

resource "aws_lambda_permission" "service_api" {
  count         = local.service_on ? 1 : 0
  statement_id  = "AllowApiGateway"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.service[0].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.api.execution_arn}/*/*"
}
