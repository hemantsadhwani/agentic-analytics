output "mlflow_app_role_arn" {
  description = "\"\" unless mlflow_app_enabled."
  value       = local.mlflow_on ? aws_iam_role.mlflow_app[0].arn : ""
}

output "mlflow_artifact_store_uri" {
  description = "\"\" unless mlflow_app_enabled."
  value       = local.mlflow_on ? local.mlflow_store : ""
}

output "mlflow_create_app_command" {
  description = "The CLI command that creates the MLflow App (runbook part D). \"\" unless mlflow_app_enabled."
  value = local.mlflow_on ? join(" ", concat([
    "aws sagemaker create-mlflow-app --name ${local.name}-mlflow",
    "--artifact-store-uri ${local.mlflow_store}",
    "--role-arn ${aws_iam_role.mlflow_app[0].arn}",
    "--model-registration-mode AutoModelRegistrationDisabled",
    "--region ${local.region} --tags",
    ], [for k, v in merge(data.aws_default_tags.this.tags, { managed_by = "aws-cli" }) : "Key=${k},Value=${v}"],
  ["--query Arn --output text"])) : ""
}

output "mlflow_tracking_arn" {
  description = "The App the pipeline logs to. \"\": the SQLite file in S3."
  value       = local.mlflow_remote ? var.mlflow_tracking_arn : ""
}
