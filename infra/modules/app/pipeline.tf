# The forecast pipeline in the cloud (ADR-0023):
#
#   CodeBuild (ARM) -- builds forecasting/Dockerfile.lambda from build/pipeline_source.zip --> ECR
#   EventBridge Scheduler (monthly, off by default) --> Lambda (container image) --> S3 forecast/
#
# Chicken and egg: the Lambda needs an image, and the image exists only after CodeBuild has run.
# So the Lambda, its schedule and its alarm are created only when var.pipeline_image_tag is set.
#
# Prod (ADR-0026) builds nothing: pipeline_build_enabled = false (no ECR repository, no CodeBuild)
# and pipeline_image_uri = the image dev built, pinned by digest. One build, two environments.

locals {
  pipeline_build = var.pipeline_build_enabled
  pipeline_on    = var.pipeline_image_uri != "" || (local.pipeline_build && var.pipeline_image_tag != "")
  # Which image the Lambda runs: the one given by digest (prod), or this repository's tag (dev).
  pipeline_image = (var.pipeline_image_uri != "" ? var.pipeline_image_uri
  : "${try(aws_ecr_repository.pipeline[0].repository_url, "")}:${var.pipeline_image_tag}")
  # The repository another environment's image lives in, as an ARN (for the pull right below).
  shared_image_parts = (var.pipeline_image_uri != ""
    ? regex("^([0-9]{12})[.]dkr[.]ecr[.]([a-z0-9-]+)[.]amazonaws[.]com/([a-z0-9._/-]+)[@:]", var.pipeline_image_uri)
  : [])
  shared_image_repo_arn = (length(local.shared_image_parts) == 3
    ? "arn:aws:ecr:${local.shared_image_parts[1]}:${local.shared_image_parts[0]}:repository/${local.shared_image_parts[2]}"
  : "")
  # ECR lifecycle rules. "last 5" alone is exactly the rule dev was created with. With
  # var.ecr_keep_tag_prefix, a first rule keeps released images (prod may run any of them).
  ecr_rule_last5 = {
    description = "keep the last 5 images"
    selection   = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 5 }
    action      = { type = "expire" }
  }
  ecr_lifecycle = (var.ecr_keep_tag_prefix == ""
    ? jsonencode({ rules = [merge({ rulePriority = 1 }, local.ecr_rule_last5)] })
    : jsonencode({ rules = [
      {
        rulePriority = 1
        description  = "keep the last 20 released images (prod runs them)"
        selection = { tagStatus = "tagged", tagPrefixList = [var.ecr_keep_tag_prefix],
        countType = "imageCountMoreThan", countNumber = 20 }
        action = { type = "expire" }
      },
      merge({ rulePriority = 2 }, local.ecr_rule_last5),
  ] }))
  build_machine = var.pipeline_architecture == "arm64" ? "ARM_CONTAINER" : "LINUX_CONTAINER"
  build_image = (var.pipeline_architecture == "arm64"
    ? "aws/codebuild/amazonlinux-aarch64-standard:3.0"
  : "aws/codebuild/amazonlinux-x86_64-standard:5.0")
}

# --- ECR: where the image lives -------------------------------------------------------------
resource "aws_ecr_repository" "pipeline" {
  count                = local.pipeline_build ? 1 : 0
  name                 = "${local.name}-pipeline"
  image_tag_mutability = "MUTABLE" # "latest" moves; each build also pushes its own content tag
  force_delete         = var.force_destroy
  image_scanning_configuration { scan_on_push = true }
}

resource "aws_ecr_lifecycle_policy" "pipeline" {
  count      = local.pipeline_build ? 1 : 0
  repository = aws_ecr_repository.pipeline[0].name
  # An image a higher-priority rule matches by tag is never expired by a lower one (ECR docs),
  # so a released image (tag prefix) outlives the "last 5" rule. Lambda needs its image to stay:
  # a function whose image is gone goes to the Failed state.
  policy = local.ecr_lifecycle
}

# Lambda pulls the image with these two actions. Written here so Terraform owns the whole
# repository policy (otherwise Lambda adds the same statement itself on first create).
data "aws_iam_policy_document" "ecr_pull" {
  statement {
    sid     = "LambdaECRImageRetrievalPolicy"
    actions = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
    condition {
      test     = "StringLike"
      variable = "aws:sourceArn"
      values = concat(["arn:aws:lambda:${local.region}:${local.account_id}:function:${local.name}-*"],
      [for n in var.ecr_pull_extra_names : "arn:aws:lambda:${local.region}:${local.account_id}:function:${n}-*"])
    }
  }
}

resource "aws_ecr_repository_policy" "pipeline" {
  count      = local.pipeline_build ? 1 : 0
  repository = aws_ecr_repository.pipeline[0].name
  policy     = data.aws_iam_policy_document.ecr_pull.json
}

# --- CodeBuild: builds the image in AWS, so no laptop needs Docker ------------------------------
resource "aws_cloudwatch_log_group" "codebuild" {
  count             = local.pipeline_build ? 1 : 0
  name              = "/aws/codebuild/${local.name}-pipeline-image"
  retention_in_days = var.log_retention_days
}

data "aws_iam_policy_document" "codebuild_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["codebuild.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "codebuild" {
  count                = local.pipeline_build ? 1 : 0
  name                 = "${local.name}-codebuild"
  assume_role_policy   = data.aws_iam_policy_document.codebuild_assume.json
  permissions_boundary = local.boundary_arn
}

data "aws_iam_policy_document" "codebuild" {
  count = local.pipeline_build ? 1 : 0
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.codebuild[0].arn}:*"]
  }
  statement {
    sid       = "ReadTheSourceZip"
    actions   = ["s3:GetObject", "s3:GetObjectVersion"]
    resources = ["${aws_s3_bucket.artifacts.arn}/build/*"]
  }
  statement {
    sid       = "SourceBucketLocation"
    actions   = ["s3:GetBucketAcl", "s3:GetBucketLocation"]
    resources = [aws_s3_bucket.artifacts.arn]
  }
  statement {
    sid       = "EcrLogin"
    actions   = ["ecr:GetAuthorizationToken"] # this action has no resource of its own
    resources = ["*"]
  }
  statement {
    sid = "PushToThisRepository"
    actions = ["ecr:BatchCheckLayerAvailability", "ecr:InitiateLayerUpload", "ecr:UploadLayerPart",
      "ecr:CompleteLayerUpload", "ecr:PutImage", "ecr:BatchGetImage",
    "ecr:GetDownloadUrlForLayer"]
    resources = [aws_ecr_repository.pipeline[0].arn]
  }
}

resource "aws_iam_role_policy" "codebuild" {
  count  = local.pipeline_build ? 1 : 0
  name   = "least-privilege"
  role   = aws_iam_role.codebuild[0].id
  policy = data.aws_iam_policy_document.codebuild[0].json
}

resource "aws_codebuild_project" "pipeline_image" {
  count         = local.pipeline_build ? 1 : 0
  name          = "${local.name}-pipeline-image"
  description   = "Builds forecasting/Dockerfile.lambda and pushes it to ECR."
  service_role  = aws_iam_role.codebuild[0].arn
  build_timeout = 30 # minutes

  source {
    type      = "S3"
    location  = "${aws_s3_bucket.artifacts.id}/build/pipeline_source.zip"
    buildspec = "infra/buildspec.yml"
  }

  artifacts { type = "NO_ARTIFACTS" }

  environment {
    type            = local.build_machine
    compute_type    = var.codebuild_compute_type
    image           = local.build_image
    privileged_mode = true # docker build needs it
    environment_variable {
      name  = "REPO_URI"
      value = aws_ecr_repository.pipeline[0].repository_url
    }
    environment_variable {
      name  = "IMAGE_TAG"
      value = "latest" # the runbook overrides it per build with the content tag
    }
  }

  logs_config {
    cloudwatch_logs { group_name = aws_cloudwatch_log_group.codebuild[0].name }
  }

  depends_on = [aws_iam_role_policy.codebuild]
}

# --- the pipeline Lambda (container image) -------------------------------------------------------
resource "aws_cloudwatch_log_group" "pipeline" {
  name              = "/aws/lambda/${local.name}-pipeline"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "pipeline" {
  name                 = "${local.name}-pipeline"
  assume_role_policy   = data.aws_iam_policy_document.lambda_assume.json
  permissions_boundary = local.boundary_arn
}

data "aws_iam_policy_document" "pipeline" {
  statement {
    sid     = "ReadWarehouseAndLastTrackingDb"
    actions = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.artifacts.arn}/${var.data_key}",
    "${aws_s3_bucket.artifacts.arn}/forecast/mlflow.db"]
  }
  statement {
    sid       = "WriteRunOutputs"
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.artifacts.arn}/forecast/*"]
  }
  statement {
    # so the first run sees "no tracking db yet" as 404, not 403
    sid       = "TellMissingFromDenied"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.artifacts.arn]
  }
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.pipeline.arn}:*"]
  }
}

resource "aws_iam_role_policy" "pipeline" {
  name   = "least-privilege"
  role   = aws_iam_role.pipeline.id
  policy = data.aws_iam_policy_document.pipeline.json
}

resource "aws_lambda_function" "pipeline" {
  count         = local.pipeline_on ? 1 : 0
  function_name = "${local.name}-pipeline"
  role          = aws_iam_role.pipeline.arn
  package_type  = "Image"
  # A tag is resolved to a digest when the function is created or updated: pushing a new image
  # under the same tag changes nothing. A new build has a new tag, so a new apply.
  # Prod gives the digest itself (var.pipeline_image_uri): exactly the image dev ran.
  image_uri     = local.pipeline_image
  architectures = [var.pipeline_architecture]
  memory_size   = var.pipeline_memory_mb
  timeout       = var.pipeline_timeout_seconds
  ephemeral_storage { size = 2048 } # /tmp: warehouse 19 MB, MLflow files, outputs
  environment {
    # + MLFLOW_TRACKING_URI when an MLflow App is set (mlflow.tf); otherwise unchanged
    variables = merge({
      ARTIFACTS_BUCKET = aws_s3_bucket.artifacts.id
      DATA_KEY         = local.sales_data_key
      FORECAST_PREFIX  = "forecast/"
      WORK_DIR         = "/tmp/pipeline"
    }, local.pipeline_mlflow_env, local.warehouse_forecast_env)
  }
  depends_on = [aws_cloudwatch_log_group.pipeline, aws_iam_role_policy.pipeline,
  aws_ecr_repository_policy.pipeline, aws_iam_role_policy.pipeline_pull_shared]
}

# Prod's pipeline runs dev's image. Same account: AWS lets Lambda pull with either the
# repository's policy or the function role's own policy (Lambda docs, "Amazon ECR permissions").
# This is the role side; dev's repository policy also names prod (ecr_pull_extra_names).
resource "aws_iam_role_policy" "pipeline_pull_shared" {
  count = local.shared_image_repo_arn != "" ? 1 : 0
  name  = "pull-the-shared-image"
  role  = aws_iam_role.pipeline.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid      = "PullTheImageDevBuilt"
      Effect   = "Allow"
      Action   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"]
      Resource = local.shared_image_repo_arn
    }]
  })
}

# A failed training run is not retried: the alarm tells a person, who looks at the log first.
resource "aws_lambda_function_event_invoke_config" "pipeline" {
  count                  = local.pipeline_on ? 1 : 0
  function_name          = aws_lambda_function.pipeline[0].function_name
  maximum_retry_attempts = 0
}

# --- the monthly schedule --------------------------------------------------------------------------
data "aws_iam_policy_document" "scheduler_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  count                = local.pipeline_on ? 1 : 0
  name                 = "${local.name}-scheduler"
  assume_role_policy   = data.aws_iam_policy_document.scheduler_assume.json
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "scheduler" {
  count = local.pipeline_on ? 1 : 0
  name  = "invoke-the-pipeline"
  role  = aws_iam_role.scheduler[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid      = "InvokeThePipeline"
      Effect   = "Allow"
      Action   = "lambda:InvokeFunction"
      Resource = aws_lambda_function.pipeline[0].arn
    }]
  })
}

resource "aws_scheduler_schedule" "pipeline" {
  count                        = local.pipeline_on ? 1 : 0
  name                         = "${local.name}-pipeline-monthly"
  schedule_expression          = var.pipeline_schedule
  schedule_expression_timezone = "UTC"
  state                        = var.pipeline_schedule_enabled ? "ENABLED" : "DISABLED"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_lambda_function.pipeline[0].arn
    role_arn = aws_iam_role.scheduler[0].arn
    input    = jsonencode({})
    retry_policy { maximum_retry_attempts = 0 }
  }
}
