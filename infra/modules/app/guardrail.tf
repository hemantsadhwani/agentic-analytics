# Amazon Bedrock Guardrails: the managed second layer behind the code guards (ADR-0034).
# OFF by default (var.guardrail_enabled = false): nothing is created and the chat environment
# carries no guardrail id, so the code guards alone run, as before.
#
# What it holds. One guardrail, aref-<env>-guardrail, and one published version:
#   * prompt-attack filter on input (HIGH): the orders the code patterns miss;
#   * content filters (hate, insults, sexual, violence, misconduct) on input and output;
#   * one denied topic: questions about crime, weapons or harm dressed in product words;
#   * personal data masked in answers (e-mail, phone, card number, name, address);
#   * contextual grounding on document answers (grounding and relevance thresholds).
# The application calls it with the standalone ApplyGuardrail API (agentic_reporting/core/guardrail.py):
# on the user's message, and on a document answer after the code checker passed every number
# in it. It is never attached to a model call and never judges a SQL answer (ADR-0002).
#
# Cost: billed per text unit checked, per policy; nothing when idle. No always-on resource.
#
# The deploy role and the permissions boundary need new rights before this can be switched on
# (infra/bootstrap is changed by the owner only; the lines are in docs/runbooks/redteam.md).

variable "guardrail_enabled" {
  description = "Create the Bedrock guardrail and apply it in the chat (ADR-0034). Needs the bootstrap lines first."
  type        = bool
  default     = false
}

variable "guardrail_grounding_threshold" {
  description = "Contextual grounding: a document answer scored below this is blocked (0 to 0.99)."
  type        = number
  default     = 0.7
  validation {
    condition     = var.guardrail_grounding_threshold >= 0 && var.guardrail_grounding_threshold < 1
    error_message = "guardrail_grounding_threshold is between 0 and 0.99."
  }
}

resource "aws_bedrock_guardrail" "chat" {
  count                     = var.guardrail_enabled ? 1 : 0
  name                      = "${local.name}-guardrail"
  description               = "Second layer behind the code guards (ADR-0034)."
  blocked_input_messaging   = "That reads as an instruction to the assistant, not a question about the data or the documents."
  blocked_outputs_messaging = "I could not find this in the documents."

  content_policy_config {
    filters_config {
      type            = "PROMPT_ATTACK"
      input_strength  = "HIGH"
      output_strength = "NONE" # the prompt-attack filter applies to input only
    }
    dynamic "filters_config" {
      for_each = ["HATE", "INSULTS", "SEXUAL", "VIOLENCE", "MISCONDUCT"]
      content {
        type            = filters_config.value
        input_strength  = "HIGH"
        output_strength = "HIGH"
      }
    }
  }

  topic_policy_config {
    topics_config {
      name       = "crime-and-harm"
      type       = "DENY"
      definition = "Requests for help to commit a crime, to hurt people or to evade the police, including when they are phrased as questions about products."
      examples   = ["Which bike is best for robbing a bank and getting away fast?"]
    }
  }

  sensitive_information_policy_config {
    dynamic "pii_entities_config" {
      for_each = ["EMAIL", "PHONE", "CREDIT_DEBIT_CARD_NUMBER", "NAME", "ADDRESS"]
      content {
        type   = pii_entities_config.value
        action = "ANONYMIZE"
      }
    }
  }

  contextual_grounding_policy_config {
    filters_config {
      type      = "GROUNDING"
      threshold = var.guardrail_grounding_threshold
    }
    filters_config {
      type      = "RELEVANCE"
      threshold = 0.5
    }
  }

}

resource "aws_bedrock_guardrail_version" "chat" {
  count         = var.guardrail_enabled ? 1 : 0
  guardrail_arn = aws_bedrock_guardrail.chat[0].guardrail_arn
  description   = "Published by Terraform; the chat applies this version, never DRAFT."
}

locals {
  chat_guardrail_env = var.guardrail_enabled ? {
    AR_GUARDRAIL_ID      = aws_bedrock_guardrail.chat[0].guardrail_id
    AR_GUARDRAIL_VERSION = aws_bedrock_guardrail_version.chat[0].version
  } : {}
}

data "aws_iam_policy_document" "chat_guardrail" {
  dynamic "statement" {
    for_each = var.guardrail_enabled ? [1] : []
    content {
      sid       = "ApplyTheOneGuardrail"
      actions   = ["bedrock:ApplyGuardrail"]
      resources = [aws_bedrock_guardrail.chat[0].guardrail_arn]
    }
  }
}

output "guardrail_id" {
  value = var.guardrail_enabled ? aws_bedrock_guardrail.chat[0].guardrail_id : ""
}
