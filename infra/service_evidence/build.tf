# The image: a source zip in S3 -> CodeBuild (ARM, Docker) -> ECR. Nothing is built on a laptop.
resource "aws_s3_bucket" "build" {
  bucket        = "${local.name}-build-${local.account_id}"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "build" {
  bucket                  = aws_s3_bucket.build.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_ecr_repository" "service" {
  name                 = "${local.name}-service"
  image_tag_mutability = "IMMUTABLE" # a tag is a content hash: it must never point elsewhere
  force_delete         = true
  image_scanning_configuration { scan_on_push = true }
}

resource "aws_cloudwatch_log_group" "codebuild" {
  name              = "/aws/codebuild/${local.name}-image"
  retention_in_days = 7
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
  name               = "${local.name}-codebuild"
  assume_role_policy = data.aws_iam_policy_document.codebuild_assume.json
}

data "aws_iam_policy_document" "codebuild" {
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.codebuild.arn}:*"]
  }
  statement {
    sid       = "ReadTheSourceZip"
    actions   = ["s3:GetObject", "s3:GetObjectVersion"]
    resources = ["${aws_s3_bucket.build.arn}/build/*"]
  }
  statement {
    sid       = "SourceBucketLocation"
    actions   = ["s3:GetBucketAcl", "s3:GetBucketLocation"]
    resources = [aws_s3_bucket.build.arn]
  }
  statement {
    sid       = "EcrLogin"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }
  statement {
    sid = "PushToThisRepository"
    actions = ["ecr:BatchCheckLayerAvailability", "ecr:InitiateLayerUpload", "ecr:UploadLayerPart",
      "ecr:CompleteLayerUpload", "ecr:PutImage", "ecr:BatchGetImage",
    "ecr:GetDownloadUrlForLayer"]
    resources = [aws_ecr_repository.service.arn]
  }
}

resource "aws_iam_role_policy" "codebuild" {
  name   = "least-privilege"
  role   = aws_iam_role.codebuild.id
  policy = data.aws_iam_policy_document.codebuild.json
}

resource "aws_codebuild_project" "image" {
  name          = "${local.name}-image"
  description   = "Builds infra/service/Dockerfile (the agent service), smoke-tests it, pushes it to ECR."
  service_role  = aws_iam_role.codebuild.arn
  build_timeout = 30

  source {
    type      = "S3"
    location  = "${aws_s3_bucket.build.id}/build/service_source.zip"
    buildspec = "buildspec.yml"
  }

  artifacts { type = "NO_ARTIFACTS" }

  environment {
    type            = "ARM_CONTAINER"
    compute_type    = "BUILD_GENERAL1_SMALL"
    image           = "aws/codebuild/amazonlinux-aarch64-standard:3.0"
    privileged_mode = true # docker build needs it
    environment_variable {
      name  = "REPO_URI"
      value = aws_ecr_repository.service.repository_url
    }
    environment_variable {
      name  = "IMAGE_TAG"
      value = "unset" # the runbook passes the content tag per build
    }
  }

  logs_config {
    cloudwatch_logs { group_name = aws_cloudwatch_log_group.codebuild.name }
  }

  depends_on = [aws_iam_role_policy.codebuild]
}
