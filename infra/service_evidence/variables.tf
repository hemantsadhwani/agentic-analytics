variable "region" {
  type    = string
  default = "ap-south-1"
}

variable "aws_profile" {
  description = "The showcase builder profile. Never the default profile (the trading bot's)."
  type        = string
  default     = "agentic"
}

variable "name" {
  type    = string
  default = "aref-svc"
}

variable "dev_name" {
  description = "The dev environment this runtime serves (its tables, bucket, report Lambda)."
  type        = string
  default     = "aref-dev"
}

variable "image_tag" {
  description = "The image tag CodeBuild pushed (infra/package_service_source.py prints it). Empty = no task runs yet."
  type        = string
  default     = ""
}

variable "desired_count" {
  description = "Fargate tasks. 0 until an image exists."
  type        = number
  default     = 1
}

variable "auth_issuer" {
  description = "The dev user pool's issuer URL: tokens are verified in the service against it."
  type        = string
}

variable "auth_client_id" {
  description = "The dev web app client id (the client_id claim every access token must carry)."
  type        = string
}

variable "chat_model" {
  type    = string
  default = "google.gemma-3-12b-it"
}

variable "embed_model" {
  type    = string
  default = "amazon.titan-embed-text-v2:0"
}

variable "daily_call_cap" {
  type    = number
  default = 100
}

variable "daily_usd_cap" {
  type    = number
  default = 0.5
}

variable "task_cpu" {
  type    = number
  default = 1024
}

variable "task_memory" {
  type    = number
  default = 2048
}
