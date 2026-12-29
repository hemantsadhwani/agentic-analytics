# "Why did it change" investigations (ADR-0035): a planner, four agents at the same time, a
# code checker, a checked writer. They run inside the chat core, so they need no new resource:
# only two environment values on the functions that run the core, and the right to call the
# planner's model.
#
# Where they run. Only the two AG-UI routes ask the core for one (api/routes/chat.py sets the internal
# "investigate" flag there; the buffered routes and the raw Lambda handlers drop it). The AG-UI
# function (agui.tf) serves those routes; the service function (service.tf) and the zip chat
# function (api.tf) run the same chat core with the same environment (local.chat_env), so all
# three get the values and the role (aws_iam_role.chat, shared) gets the model. A function that
# never receives the flag never investigates, whatever its environment says.
#
# The kill switch: var.investigate_enabled = false sets INVESTIGATE_ENABLED=0 and the core answers
# a "why" question exactly as before (not understood, with ways to ask instead). It is a plain
# environment change (the functions update in place), nothing is created or destroyed.

variable "investigate_enabled" {
  description = "Kill switch for investigations (ADR-0035). false: a \"why did it change\" question is answered as before the feature."
  type        = bool
  default     = true
}

variable "planner_model" {
  description = "Bedrock model for every investigation decision (planner, cut picks, follow-ups, the summary). DeepSeek V3.2 by default, in region (the model the R1.0 planner spike used)."
  type        = string
  default     = "deepseek.v3.2"
  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9.:-]+$", var.planner_model))
    error_message = "planner_model is a Bedrock foundation-model id such as deepseek.v3.2."
  }
}

variable "planner_mode" {
  description = "When the planner model is asked (ADR-0035): when_needed = code measures every split first and the planner plans round 2 only when no part stands out; always = the planner plans both rounds, as before 27 Dec 2026 (the way back); never = code only."
  type        = string
  default     = "when_needed"
  validation {
    condition     = contains(["when_needed", "always", "never"], var.planner_mode)
    error_message = "planner_mode is when_needed, always or never."
  }
}

locals {
  chat_investigate_env = {
    INVESTIGATE_PLANNER = var.planner_mode
    INVESTIGATE_ENABLED = var.investigate_enabled ? "1" : "0"
    PLANNER_MODEL       = var.planner_model
  }
  # The role may already call this model: it is the chat model (api.tf), or the graph route's
  # fallback when the graph is on (graph.tf: the same deepseek.v3.2 by default). Then no second
  # statement is added; a plan for this change shows no IAM difference in that case.
  planner_already_granted = contains(compact([
    var.chat_model,
    local.graph_on ? var.graph_fallback_model : "",
  ]), var.planner_model)
}

data "aws_iam_policy_document" "chat_investigate" {
  dynamic "statement" {
    for_each = var.investigate_enabled && !local.planner_already_granted ? [1] : []
    content {
      sid       = "InvestigationPlannerModel"
      actions   = ["bedrock:InvokeModel"] # the Converse API is authorised as InvokeModel
      resources = ["arn:aws:bedrock:${local.region}::foundation-model/${var.planner_model}"]
    }
  }
}

output "investigate_enabled" {
  value = var.investigate_enabled
}

output "planner_model" {
  value = var.planner_model
}
