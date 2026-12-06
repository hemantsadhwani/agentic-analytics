# Optional (var.mlflow_app_enabled): MLflow on AWS, as a SageMaker AI "MLflow App" (serverless
# MLflow, ADR-0023). The pipeline Lambda then logs runs and registers models there, instead of
# the SQLite file it keeps in S3 (forecasting/registry.py, forecasting/lambda_handler.py).
#
#   pipeline Lambda --SigV4, sagemaker:CallMlflowAppApi--> MLflow App (runs, metrics, registry)
#        |                                                    |
#        +--- s3:PutObject (the client uploads artifacts) --> s3://<artifacts>/mlflow/ <-- app role
#
# Who creates the App: the AWS CLI, by hand (runbook part D). The resource
# aws_sagemaker_mlflow_app exists only in the AWS provider 6.35.0 and later; this repo pins
# ~> 5.70 (a live stack: a major provider upgrade is its own change). So Terraform makes the
# App's role and prints the exact create command (output mlflow_create_app_command); the ARN
# the CLI returns comes back in as var.mlflow_tracking_arn.
#
# Two steps, so nothing points at an App that does not exist yet:
#   1. apply -var mlflow_app_enabled=true                    -> the App role (and the command)
#   2. apply ... -var mlflow_tracking_arn=<the App's ARN>     -> the pipeline's rights + its env

locals {
  mlflow_on     = var.mlflow_app_enabled
  mlflow_remote = var.mlflow_app_enabled && var.mlflow_tracking_arn != ""
  mlflow_prefix = "mlflow/"
  mlflow_store  = "s3://${aws_s3_bucket.artifacts.id}/${local.mlflow_prefix}"
  # Added to the pipeline Lambda's environment in pipeline.tf; an empty map when off (no change).
  pipeline_mlflow_env = local.mlflow_remote ? { MLFLOW_TRACKING_URI = var.mlflow_tracking_arn } : {}
}

# --- the role the MLflow App itself uses, for its artifact store -------------------------------
# AWS's example policy grants s3:Get*, s3:Put*, s3:List* on "*" (and the CLI help says
# AmazonS3FullAccess). Here: one prefix of one bucket. The SageMaker Model Registry actions in
# AWS's example are left out: the App is created with AutoModelRegistrationDisabled.
data "aws_iam_policy_document" "mlflow_app_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["sagemaker.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "mlflow_app" {
  count                = local.mlflow_on ? 1 : 0
  name                 = "${local.name}-mlflow-app"
  assume_role_policy   = data.aws_iam_policy_document.mlflow_app_assume.json
  permissions_boundary = local.boundary_arn
}

data "aws_iam_policy_document" "mlflow_app" {
  statement {
    sid       = "ArtifactObjects"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = ["${aws_s3_bucket.artifacts.arn}/${local.mlflow_prefix}*"]
  }
  statement {
    sid       = "ListOnlyTheMlflowPrefix"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.artifacts.arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["mlflow", "${local.mlflow_prefix}*"]
    }
  }
  statement {
    sid       = "BucketRegion"
    actions   = ["s3:GetBucketLocation"]
    resources = [aws_s3_bucket.artifacts.arn]
  }
}

resource "aws_iam_role_policy" "mlflow_app" {
  count  = local.mlflow_on ? 1 : 0
  name   = "artifact-store-prefix-only"
  role   = aws_iam_role.mlflow_app[0].id
  policy = data.aws_iam_policy_document.mlflow_app.json
}

# --- the pipeline's extra rights, once the App exists -------------------------------------------
# sagemaker:CallMlflowAppApi is the one data-plane action for MLflow Apps, and it takes the
# mlflow-app resource, so it is scoped to this one App. The client (sagemaker-mlflow, default
# mode) uploads artifacts straight to S3 with the Lambda's own credentials, so the pipeline also
# needs PutObject on the prefix (ListBucket on the bucket it has already, in pipeline.tf).
resource "aws_iam_role_policy" "pipeline_mlflow" {
  count = local.mlflow_remote ? 1 : 0
  name  = "mlflow-app"
  role  = aws_iam_role.pipeline.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "CallThisMlflowApp", Effect = "Allow", Action = "sagemaker:CallMlflowAppApi",
      Resource = var.mlflow_tracking_arn },
      { Sid = "MlflowArtifacts", Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject"],
      Resource = "${aws_s3_bucket.artifacts.arn}/${local.mlflow_prefix}*" },
    ]
  })
}

# Tags for the CLI-made App: the provider's default tags, but it is not managed by Terraform.
data "aws_default_tags" "this" {}
