variable "mlflow_app_enabled" {
  description = "MLflow on AWS: the SageMaker MLflow App's role (runbook part D). Off by default."
  type        = bool
  default     = false
}

variable "mlflow_tracking_arn" {
  description = "The MLflow App's ARN from `aws sagemaker create-mlflow-app`. \"\": SQLite file in S3."
  type        = string
  default     = ""
}
