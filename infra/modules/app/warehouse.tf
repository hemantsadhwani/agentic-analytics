# The sales warehouse (ADR-0050): Aurora DSQL, where the live site reads its numbers.
#
#   aref-<env>-sales      writes each published version into its own schema, then the names file
#   aref-<env>-pipeline   writes each forecast run into its own schema, then the marker file
#   every function that answers a question signs in as "aref_reader", a role that can only read
#
# Three stages, so the site moves only after the database was checked:
#   off    nothing here exists; the site reads the file packed with it
#   load   the cluster exists and the sales pipeline fills it; the site still reads its own file
#   read   the site and the forecasts read the cluster. Going back is this one word and a deploy.
#
# Cost: storage only when nobody asks, a few cents a month. A question's query costs about $0.0002.

variable "sales_warehouse" {
  description = "Aurora DSQL for sales and forecasts (ADR-0050): off, load (filled, not read) or read. Needs sales_pipeline_enabled."
  type        = string
  default     = "off"
  validation {
    condition     = contains(["off", "load", "read"], var.sales_warehouse)
    error_message = "sales_warehouse is off, load or read."
  }
  validation {
    condition     = var.sales_warehouse == "off" || var.sales_pipeline_enabled
    error_message = "The warehouse is filled by the sales pipeline: switch sales_pipeline_enabled on first."
  }
}

locals {
  warehouse_on       = var.sales_warehouse != "off" && local.sales_on
  warehouse_read     = local.warehouse_on && var.sales_warehouse == "read"
  warehouse_role     = "aref_reader" # the database role, made by the sales pipeline (warehouse_write.py)
  warehouse_endpoint = local.warehouse_on ? "${aws_dsql_cluster.sales[0].identifier}.dsql.${local.region}.on.aws" : ""
  names_key          = "data/sales_names.sqlite"
  # What the forecast pipeline, the demand agent and the document pipeline open instead of the full file.
  sales_data_key = local.warehouse_read ? local.names_key : var.data_key

  # Every AWS role whose function answers from the numbers.
  warehouse_readers = local.warehouse_on ? merge(
    { chat = aws_iam_role.chat, pipeline = aws_iam_role.pipeline },
    local.mcp_on ? { mcp = aws_iam_role.mcp[0] } : {},
    local.auth_on ? { report = aws_iam_role.report[0] } : {},
    local.demand_on ? { demand_worker = aws_iam_role.demand_worker[0] } : {},
    local.long_on ? { long = aws_iam_role.long[0] } : {},
    local.tower_on ? { tower = aws_iam_role.tower[0] } : {},
    local.screening_on ? { ingest = aws_iam_role.ingest[0] } : {}, # the clash check (ADR-0048)
  ) : {}

  # The address, as soon as the cluster exists: after a step back from "read", the forecast store in S3 still
  # points to the cluster until the next forecast run. An app without the names file never uses it.
  warehouse_reader_env = local.warehouse_on ? {
    SALES_WAREHOUSE_URL = "dsql://${local.warehouse_role}@${local.warehouse_endpoint}"
  } : {}
  # The functions that carry the packed file open the names file instead.
  warehouse_app_env = merge(local.warehouse_reader_env, local.warehouse_read ? { SALES_NAMES_KEY = local.names_key } : {})
  # The sales pipeline writes as soon as the cluster exists; the forecast pipeline only when it is read.
  warehouse_sales_env = local.warehouse_on ? {
    SALES_WAREHOUSE_URL = "dsql://admin@${local.warehouse_endpoint}"
    SALES_READER        = local.warehouse_role
    SALES_READER_ARNS   = join(",", [for key in sort(keys(local.warehouse_readers)) : local.warehouse_readers[key].arn])
    ARTIFACTS_BUCKET    = aws_s3_bucket.artifacts.id
  } : {}
  warehouse_forecast_env = merge(local.warehouse_reader_env, local.warehouse_read ? {
    SALES_WAREHOUSE_OWNER_URL = "dsql://admin@${local.warehouse_endpoint}"
    SALES_READER              = local.warehouse_role
  } : {})
}

output "warehouse_function" {
  description = "The function that lets a new reader into the warehouse ({\"step\": \"grant\"}, sent by each deploy). \"\" without a warehouse."
  value       = local.warehouse_on ? aws_lambda_function.sales[0].function_name : ""
}

resource "aws_dsql_cluster" "sales" {
  count                       = local.warehouse_on ? 1 : 0
  deletion_protection_enabled = false # every row can be loaded again from gold
  tags                        = { Name = "${local.name}-sales" }
}

# Sign in as the reader, and see the names file. The database lets that role read, and nothing else.
resource "aws_iam_role_policy" "warehouse_reader" {
  for_each = local.warehouse_readers
  name     = "sales-warehouse-read"
  role     = each.value.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "SignInAsReader", Effect = "Allow", Action = "dsql:DbConnect", Resource = aws_dsql_cluster.sales[0].arn },
      { Sid = "ReadTheNamesFile", Effect = "Allow", Action = "s3:GetObject", Resource = "${aws_s3_bucket.artifacts.arn}/${local.names_key}" },
    ]
  })
}

# The two writers sign in as the owner. The sales pipeline also writes the one names file.
resource "aws_iam_role_policy" "warehouse_owner" {
  for_each = local.warehouse_on ? { sales = aws_iam_role.sales[0].id, pipeline = aws_iam_role.pipeline.id } : {}
  name     = "sales-warehouse-write"
  role     = each.value
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [for statement in [
      { Sid = "SignInAsOwner", Effect = "Allow", Action = ["dsql:DbConnectAdmin"], Resource = aws_dsql_cluster.sales[0].arn },
      { Sid = "WriteTheNamesFile", Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject"], Resource = "${aws_s3_bucket.artifacts.arn}/${local.names_key}" },
      { Sid = "TellMissingFromDenied", Effect = "Allow", Action = ["s3:ListBucket"], Resource = aws_s3_bucket.artifacts.arn },
    ] : statement if each.key == "sales" || statement.Sid == "SignInAsOwner"]
  })
}
