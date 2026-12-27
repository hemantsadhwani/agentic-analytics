# How big this environment is (ADR-0044): one setting, the same code.
#
#   demo (dev and prod today)  small limits; nothing that bills while nobody asks
#   full (designed, not run)   limits for one million users, and our own encryption key
#
# "full" also needs two quota increases that Terraform cannot give: 1,000 Lambda copies in the
# account (400 today) and 100 guardrail text units a second (25 today).

variable "capacity" {
  description = "demo: today's limits. full: sized for one million users (ADR-0044); needs quota increases first."
  type        = string
  default     = "demo"
  validation {
    condition     = contains(["demo", "full"], var.capacity)
    error_message = "capacity is \"demo\" or \"full\"."
  }
}

locals {
  full_size = var.capacity == "full"
  size = local.full_size ? {
    streams         = 400 # 226 answers at once at the peak, plus room
    api_rate        = 100 # requests a second
    api_burst       = 200
    public_calls    = 10000   # the public page stays small: a company's users sign in
    signed_in_calls = 1000000 # 500,000 a day expected
    usd_a_day       = 300     # $155 a day of model use expected
    } : {
    streams         = var.agui_concurrency
    api_rate        = var.api_rate_limit
    api_burst       = var.api_burst_limit
    public_calls    = var.daily_call_cap
    signed_in_calls = var.web_daily_calls_total
    usd_a_day       = var.daily_usd_cap
  }
  own_key_arn = local.full_size ? aws_kms_key.app[0].arn : null
}

# Our own key: we can switch it off, and CloudTrail shows each use. $1 a month plus requests, so
# full size only. At demo size everything is encrypted with the keys AWS manages.
resource "aws_kms_key" "app" {
  count                   = local.full_size ? 1 : 0
  description             = "${local.name}: tables, artifacts bucket and the client secret."
  enable_key_rotation     = true
  deletion_window_in_days = 30
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "TheAccountManagesIt", Effect = "Allow", Action = "kms:*", Resource = "*",
      Principal = { AWS = "arn:aws:iam::${local.account_id}:root" } },
      { Sid    = "OnlyThroughTheStores", Effect = "Allow", Resource = "*", Principal = { AWS = "*" },
        Action = ["kms:Encrypt", "kms:Decrypt", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:DescribeKey", "kms:CreateGrant"],
        Condition = { StringEquals = {
          "kms:CallerAccount" = local.account_id
          "kms:ViaService"    = [for s in ["dynamodb", "s3", "secretsmanager"] : "${s}.${local.region}.amazonaws.com"]
      } } },
    ]
  })
}

resource "aws_kms_alias" "app" {
  count         = local.full_size ? 1 : 0
  name          = "alias/${local.name}"
  target_key_id = aws_kms_key.app[0].key_id
}
