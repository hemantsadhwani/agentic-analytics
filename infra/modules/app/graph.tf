# The knowledge graph route (ADR-0030): the chat may READ one Neptune graph session.
#
# The graph itself is not made here: Terraform's AWS provider cannot create a graph session yet
# (only provisioned graphs, which bill every hour). infra/neptune_graph.py makes it, by name,
# idempotently, in the deploy workflow; its id comes in as var.kg_graph_id. "" = no graph route
# (graph questions go to the documents, as before).

variable "kg_graph_id" {
  description = "Neptune Analytics graph id (g-...) from infra/neptune_graph.py ensure. \"\": no graph route."
  type        = string
  default     = ""
  validation {
    condition     = can(regex("^(g-[a-z0-9]+)?$", var.kg_graph_id))
    error_message = "kg_graph_id is a Neptune graph id like g-abc123, or empty."
  }
}

variable "graph_fallback_model" {
  description = "Bedrock model that gets a graph question once when the chat model's Cypher is refused (24/24 with Gemma in the benchmark)."
  type        = string
  default     = "deepseek.v3.2"
}

locals {
  graph_on  = var.kg_graph_id != ""
  graph_arn = "arn:aws:neptune-graph:${local.region}:${local.account_id}:graph/${var.kg_graph_id}"
  chat_graph_env = local.graph_on ? {
    NEPTUNE_GRAPH_ID     = var.kg_graph_id
    GRAPH_FALLBACK_MODEL = var.graph_fallback_model
  } : {}
}

# Read-only: a query on a graph session also starts its idle compute, which IAM calls
# StartGraph (compute only; it reads and writes no data). No Write/DeleteDataViaQuery, so a
# write that got past the Cypher guard is refused by Neptune itself.
data "aws_iam_policy_document" "chat_graph" {
  dynamic "statement" {
    for_each = local.graph_on ? [1] : []
    content {
      sid       = "ReadTheKnowledgeGraph"
      actions   = ["neptune-graph:ReadDataViaQuery", "neptune-graph:StartGraph"]
      resources = [local.graph_arn]
    }
  }
  dynamic "statement" {
    for_each = local.graph_on ? [1] : []
    content {
      sid       = "GraphFallbackModel"
      actions   = ["bedrock:InvokeModel"]
      resources = ["arn:aws:bedrock:${local.region}::foundation-model/${var.graph_fallback_model}"]
    }
  }
}

output "kg_graph_id" {
  value = var.kg_graph_id
}
