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
  default = "aref-vllm-bench"
}

variable "dev_name" {
  description = "The dev environment whose artifacts bucket receives the results (read/write one prefix)."
  type        = string
  default     = "aref-dev"
}

variable "run_id" {
  description = "Names the S3 prefix evidence/vllm/<run_id>/ (e.g. base-2026-12-10)."
  type        = string
}

variable "instance_type" {
  type    = string
  default = "g5.xlarge" # 1 x A10G 24 GB, 4 vCPU; $1.208/h on demand in ap-south-1 (9 Dec 2026)
}

variable "ami_id" {
  description = "Deep Learning Base OSS Nvidia Driver GPU AMI (Ubuntu 22.04) 20261204, ap-south-1."
  type        = string
  default     = "ami-03038454c3db3afb4"
}

variable "max_minutes" {
  description = "Hard stop: the box powers off (and so terminates) after this many minutes, whatever happens."
  type        = number
  default     = 300
}

variable "model_id" {
  type    = string
  default = "Qwen/Qwen3-4B-Instruct-2507" # Apache-2.0 (model card, checked 10 Dec 2026)
}

variable "model_revision" {
  description = "Pinned Hugging Face commit, so a re-run measures the same weights."
  type        = string
  default     = "cdbee75f17c01a7cc42f958dc650907174af0554"
}

variable "modes" {
  description = "Base-model run: which servings to measure (bf16, w4a16)."
  type        = string
  default     = "bf16 w4a16"
}

variable "adapters" {
  description = <<-EOT
    The tuned LoRA adapters, "reader-pilot=s3://.../finetune/adapters/<x>/,reader-full=s3://...".
    Empty = base-model run. Set = adapter run: score the arms on the dev questions, bench the full
    adapter (LoRA and merged), then hold, serving, until control/run_sealed orders the G3 run.
  EOT
  type        = string
  default     = ""
}

variable "concurrency" {
  type    = string
  default = "1,2,4,8,16,32,64"
}
