# The image: this commit's demand_agent on dev's pipeline image, built by CodeBuild on an ARM machine.
resource "aws_ecr_repository" "agent" {
  name                 = local.name
  image_tag_mutability = "IMMUTABLE"
  force_delete         = true
}

resource "aws_ecr_repository_policy" "lambda_may_pull" {
  repository = aws_ecr_repository.agent.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Sid = "LambdaPull", Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" },
      Action = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"],
    Condition = { StringLike = { "aws:sourceArn" = "arn:aws:lambda:${local.region}:${local.account_id}:function:${local.name}-*" } } }]
  })
}

data "archive_file" "source" {
  type        = "zip"
  output_path = "${path.module}/.build/source.zip"
  dynamic "source" {
    for_each = setunion(fileset("${path.module}/../..", "demand_agent/**/*.{py,md,yaml,txt}"),
    ["infra/agentcore_trial/image/Dockerfile"])
    content {
      filename = source.value
      content  = file("${path.module}/../../${source.value}")
    }
  }
}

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

resource "aws_s3_object" "source" {
  bucket      = aws_s3_bucket.build.id
  key         = "source.zip"
  source      = data.archive_file.source.output_path
  source_hash = data.archive_file.source.output_sha256
}

resource "aws_cloudwatch_log_group" "build" {
  name              = "/aws/codebuild/${local.name}"
  retention_in_days = 7
}

resource "aws_iam_role" "build" {
  name = "${local.name}-build"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "codebuild.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "build" {
  name = "least-privilege"
  role = aws_iam_role.build.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.build.arn}:*" },
      { Effect = "Allow", Action = ["s3:GetObject", "s3:GetObjectVersion"], Resource = "${aws_s3_bucket.build.arn}/*" },
      { Effect = "Allow", Action = ["s3:GetBucketAcl", "s3:GetBucketLocation"], Resource = aws_s3_bucket.build.arn },
      { Effect = "Allow", Action = ["ecr:GetAuthorizationToken"], Resource = "*" },
      { Effect = "Allow", Action = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"],
      Resource = [aws_ecr_repository.agent.arn, "arn:aws:ecr:${local.region}:${local.account_id}:repository/aref-dev-pipeline"] },
      { Effect = "Allow", Action = ["ecr:InitiateLayerUpload", "ecr:UploadLayerPart", "ecr:CompleteLayerUpload", "ecr:PutImage"],
      Resource = aws_ecr_repository.agent.arn },
    ]
  })
}

resource "aws_codebuild_project" "image" {
  name          = local.name
  service_role  = aws_iam_role.build.arn
  build_timeout = 20
  source {
    type      = "S3"
    location  = "${aws_s3_bucket.build.id}/${aws_s3_object.source.key}"
    buildspec = file("${path.module}/image/buildspec.yml")
  }
  artifacts { type = "NO_ARTIFACTS" }
  environment {
    type            = "ARM_CONTAINER"
    compute_type    = "BUILD_GENERAL1_SMALL"
    image           = "aws/codebuild/amazonlinux-aarch64-standard:3.0"
    privileged_mode = true # docker build needs it
    environment_variable {
      name  = "BASE"
      value = data.aws_lambda_function.dev_worker.image_uri
    }
    environment_variable {
      name  = "REPO_URI"
      value = aws_ecr_repository.agent.repository_url
    }
    environment_variable {
      name  = "IMAGE_TAG"
      value = substr(data.archive_file.source.output_sha256, 0, 12)
    }
  }
  logs_config {
    cloudwatch_logs { group_name = aws_cloudwatch_log_group.build.name }
  }
  depends_on = [aws_iam_role_policy.build]
}

output "next_image_tag" { value = substr(data.archive_file.source.output_sha256, 0, 12) }
