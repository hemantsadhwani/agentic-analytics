# Variables of MLflow on AWS (mlflow.tf, ADR-0023, runbook part D).

variable "mlflow_app_enabled" {
  description = <<-EOT
    MLflow on AWS (a SageMaker MLflow App). true: the App's IAM role exists, and the output
    mlflow_create_app_command shows how to create the App. false (the default): nothing.
    Turn it off only after the App is deleted: the App uses the role for as long as it exists.
  EOT
  type        = bool
  default     = false
}

variable "mlflow_tracking_arn" {
  description = <<-EOT
    The MLflow App's ARN, from `aws sagemaker create-mlflow-app` (runbook part D). "" (the
    default): the pipeline keeps its SQLite file in S3. Set (and mlflow_app_enabled): the
    pipeline Lambda gets MLFLOW_TRACKING_URI = this ARN and the right to call this one App.
  EOT
  type        = string
  default     = ""
  validation {
    condition     = var.mlflow_tracking_arn == "" || can(regex("^arn:aws:sagemaker:[a-z0-9-]+:[0-9]{12}:mlflow-app/[A-Za-z0-9-]+$", var.mlflow_tracking_arn))
    error_message = "mlflow_tracking_arn: \"\" or arn:aws:sagemaker:<region>:<account>:mlflow-app/<id>."
  }
}
