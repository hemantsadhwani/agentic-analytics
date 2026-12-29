# The tickets MCP server (ADR-0055): the one function that opens a ticket, in the built-in store or in Jira.
#
#   the tower's step function (after a person's yes) --+
#   the chat service (reads how a ticket is doing) ----+--> function URL, AWS_IAM --> aref-<env>-tickets
#                                                             |  the state table: who holds a key, the ticket
#                                                             |  the Jira secret (only when it is named)
#                                                             +--> https://<site>.atlassian.net
#
# The same zip as the chat, with another handler (agentic_reporting/agents/action/tickets_lambda.py).
#
# Who may call it: a role that carries data.aws_iam_policy_document.call_tickets. The chat's role gets it
# here; the tower's step role gets it in its own file. Nobody else. They may call the function's URL only.
#
# Who may open a ticket: the roles in local.tickets_writer_roles, and that is the tower's step role alone. Both
# tools share the one URL and AWS cannot tell them apart, so the function checks the role that AWS names in the
# event (tickets_lambda.py). A direct call could bring a made-up event, so nobody gets the right to one here.
#
# The Jira secret is made by hand (docs/runbooks/tickets_and_jira.md), so its value is never in Terraform's
# state. This file knows only its name. An empty name: Jira is off, and no role here may read any secret.
#
# Cost when idle: nothing. The secret itself costs $0.40 a month, whether this is on or off.

variable "tickets_enabled" {
  description = "The tickets function (ADR-0055). false: nothing in tickets.tf exists. Needs auth_enabled: the tickets are in the state table."
  type        = bool
  default     = false
}

variable "jira_secret_name" {
  description = "Name of the Secrets Manager secret with the Jira account, such as aref-dev-jira. Empty: Jira is off and every ticket goes to the built-in store."
  type        = string
  default     = ""
  validation {
    condition     = var.jira_secret_name == "" || can(regex("^aref-(dev|prod)-[a-z0-9-]+$", var.jira_secret_name))
    error_message = "jira_secret_name is empty or a name such as aref-dev-jira."
  }
}

locals {
  tickets_on      = var.tickets_enabled && local.auth_on
  tickets_name    = "${local.name}-tickets"
  jira_on         = local.tickets_on && var.jira_secret_name != ""
  tickets_timeout = 60 # seconds; ticket_items.py holds a key for longer than this (BUSY_SECONDS)
  # Secrets Manager adds six random characters to a secret's ARN: ?????? is exactly them.
  jira_secret_arn = "arn:aws:secretsmanager:${local.region}:${local.account_id}:secret:${var.jira_secret_name}-??????"
  # The names of the roles that may open a ticket. Empty: nobody can, and every approved case waits without one.
  # Only the tower's step role (tower.tf): it gets to that call after a person's yes. Never the chat's role:
  # it takes text from everybody, and it only needs to read how a ticket is doing.
  tickets_writer_roles = aws_iam_role.tower[*].name
  # For every function that calls the tickets server (api.tf, the tower). Empty while off.
  tickets_env = local.tickets_on ? {
    TICKETS_MCP_URL = "${aws_lambda_function_url.tickets[0].function_url}mcp" # the URL ends in "/"
  } : {}
}

resource "aws_cloudwatch_log_group" "tickets" {
  count             = local.tickets_on ? 1 : 0
  name              = "/aws/lambda/${local.tickets_name}"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "tickets" {
  count                = local.tickets_on ? 1 : 0
  name                 = local.tickets_name
  assume_role_policy   = data.aws_iam_policy_document.lambda_assume.json
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "tickets" {
  count = local.tickets_on ? 1 : 0
  name  = "least-privilege"
  role  = aws_iam_role.tickets[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      # Tickets belong to the organisation: no person's items can be read or written with this.
      { Sid      = "TicketItems", Effect = "Allow", Action = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"],
        Resource = [aws_dynamodb_table.state[0].arn],
      Condition = { "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = ["org"] } } },
      { Sid = "Logs", Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"],
      Resource = ["${aws_cloudwatch_log_group.tickets[0].arn}:*"] },
      ], [for secret in local.jira_on ? [local.jira_secret_arn] : [] : # in the same policy: switching Jira off deletes nothing
      { Sid = "ReadTheJiraSecret", Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = [secret] }
    ])
  })
}

resource "aws_lambda_function" "tickets" {
  count            = local.tickets_on ? 1 : 0
  function_name    = local.tickets_name
  role             = aws_iam_role.tickets[0].arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "agentic_reporting.agents.action.tickets_lambda.handler"
  filename         = var.chat_lambda_zip
  source_code_hash = filebase64sha256(var.chat_lambda_zip)
  memory_size      = 512
  timeout          = local.tickets_timeout
  environment {
    variables = merge({
      STATE_TABLE      = aws_dynamodb_table.state[0].name
      PRODUCT_URL      = local.site_url # a Jira ticket links back to its case
      TICKETS_WRITERS  = join(",", local.tickets_writer_roles)
      PYTHONIOENCODING = "utf-8"
    }, local.jira_on ? { JIRA_SECRET_ID = var.jira_secret_name } : {})
  }
  depends_on = [aws_cloudwatch_log_group.tickets, aws_iam_role_policy.tickets]
}

resource "aws_lambda_function_url" "tickets" {
  count              = local.tickets_on ? 1 : 0
  function_name      = aws_lambda_function.tickets[0].function_name
  authorization_type = "AWS_IAM" # AWS checks the SigV4 signature before the function runs
}

# The right to call this one function by its URL, signed. AWS checks both actions, as in mcp.tf.
# The second one holds for calls through the URL only: see "Who may open a ticket" above.
data "aws_iam_policy_document" "call_tickets" {
  count = local.tickets_on ? 1 : 0
  statement {
    sid       = "CallTheTicketsUrl"
    actions   = ["lambda:InvokeFunctionUrl"]
    resources = [aws_lambda_function.tickets[0].arn]
    condition {
      test     = "StringEquals"
      variable = "lambda:FunctionUrlAuthType"
      values   = ["AWS_IAM"]
    }
  }
  statement {
    sid       = "CallTheTicketsFunction"
    actions   = ["lambda:InvokeFunction"]
    resources = [aws_lambda_function.tickets[0].arn]
    condition {
      test     = "Bool"
      variable = "lambda:InvokedViaFunctionUrl"
      values   = ["true"]
    }
  }
}

resource "aws_iam_role_policy" "chat_tickets" {
  count  = local.tickets_on ? 1 : 0
  name   = "call-the-tickets-function"
  role   = aws_iam_role.chat.id
  policy = data.aws_iam_policy_document.call_tickets[0].json
}
