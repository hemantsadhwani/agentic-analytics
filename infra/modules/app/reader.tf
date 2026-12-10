# The question reader (ADR-0032): a tuned Nova Micro reads the questions word matching gives up
# on. It runs as an on-demand custom-model deployment, which Bedrock offers only in us-east-1, so
# with the reader on, the question text leaves India for that one call (public sample data; the
# ADR and README say so). "" = off: the chat answers exactly as before.
#
# The chat role may call that one deployment, nothing else in us-east-1. The workload
# boundary (infra/bootstrap/boundary.json.tftpl, statement "Models": us-east-1
# custom-model-deployment/*) must allow it too;
# the boundary is applied by hand with the admin profile, never by the deploy role.

variable "reader_model_arn" {
  description = "Bedrock custom-model deployment ARN of the tuned question reader (us-east-1). \"\": reader off."
  type        = string
  default     = ""
  validation {
    condition     = can(regex("^(arn:aws:bedrock:us-east-1:[0-9]{12}:custom-model-deployment/[a-z0-9]+)?$", var.reader_model_arn))
    error_message = "reader_model_arn is a us-east-1 custom-model-deployment ARN, or empty."
  }
}

variable "reader_timeout_s" {
  description = "Seconds the chat waits for the reader before it answers as it would without it."
  type        = number
  default     = 4
}

locals {
  reader_on = var.reader_model_arn != ""
  chat_reader_env = local.reader_on ? {
    READER_MODEL_ID  = var.reader_model_arn
    READER_TIMEOUT_S = tostring(var.reader_timeout_s)
  } : {}
}

data "aws_iam_policy_document" "chat_reader" {
  dynamic "statement" {
    for_each = local.reader_on ? [1] : []
    content {
      sid       = "TunedQuestionReader"
      actions   = ["bedrock:InvokeModel"] # the Converse API is authorised as InvokeModel
      resources = [var.reader_model_arn]
    }
  }
}

output "reader_model_arn" {
  value = var.reader_model_arn
}
