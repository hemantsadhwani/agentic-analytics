# The sales data pipeline (ADR-0047): files -> raw -> silver -> gold, checked, on S3 and Glue.
#
#   s3://aref-<env>-sales-<account>/incoming/<source>/...      an approved sender puts a file here
#        |
#   EventBridge Scheduler  aref-<env>-sales-daily              once a day
#        v
#   state machine  aref-<env>-sales   land -> plan -> silver -> gold -> balance -> publish -> load -> refresh
#        |                            nothing new: straight to the end; a person must look: Failed, alarm
#        v
#   aref-<env>-sales   the pipeline image with its own command (sales_pipeline.handler), one step per call
#        v
#   Glue databases aref_<env>_sales_gold, _silver, _ops, read with the Athena workgroup aref-<env>-sales
#
# The tables' columns come from specs/sales_tables.yaml, the file the pipeline itself reads.
# The live site reads none of this, unless the warehouse is on (warehouse.tf, ADR-0050).
#
# Off by default. The deploy role may not touch Glue or Athena yet: the owner applies one bootstrap policy
# first (docs/runbooks/sales_pipeline.md). The function itself needs neither.
#
# Cost when idle: about 100 MB in S3, one short run a day and two alarms, about $0.21 a month. No
# cluster, no crawler. Glue's first million tables are free; Athena bills per query, at least 10 MB each.

variable "sales_pipeline_enabled" {
  description = "The sales data pipeline (raw, silver, gold on S3 and Glue; ADR-0047). false: nothing in sales.tf exists."
  type        = bool
  default     = false
}

variable "sales_schedule" {
  description = "When the sales pipeline runs (EventBridge Scheduler expression, UTC). Default: 01:00 every day."
  type        = string
  default     = "cron(0 1 * * ? *)"
}

variable "sales_memory_mb" {
  description = "Sales function memory. A whole run on the sample peaked at 516 MB on a laptop; more memory also means more CPU."
  type        = number
  default     = 3008
}

locals {
  sales_on       = var.sales_pipeline_enabled && local.pipeline_on
  sales_name     = "${local.name}-sales"
  sales_fn_arn   = local.sales_on ? aws_lambda_function.sales[0].arn : ""
  sales_sfn_arn  = local.sales_on ? aws_sfn_state_machine.sales[0].arn : ""
  sales_bucket   = "${local.name}-sales-${local.account_id}"
  sales_contract = yamldecode(file("${path.module}/../../../specs/sales_tables.yaml"))

  # layer -> table -> { about, columns }. Every copied table also carries the lineage columns.
  sales_tables = {
    gold = merge(
      { for t in local.sales_contract.tables : t.gold => { about = t.about, columns = concat(t.columns, local.sales_contract.lineage) } },
    { (local.sales_contract.monthly_sales.gold) = { about = local.sales_contract.monthly_sales.about, columns = local.sales_contract.monthly_sales.columns } })
    silver = merge(
      { for t in local.sales_contract.tables : t.silver => { about = t.about, columns = concat(t.columns, local.sales_contract.lineage) } },
    { for name, t in local.sales_contract.side_tables : name => { about = t.about, columns = t.columns } })
    ops = { for name, t in local.sales_contract.ops_tables : name => { about = t.about, columns = t.columns } }
  }
  sales_databases = { for layer in ["gold", "silver", "ops"] : layer => "${replace(local.name, "-", "_")}_sales_${layer}" }
  sales_parquet = local.sales_on ? merge([for layer in ["gold", "silver"] :
  { for name, t in local.sales_tables[layer] : "${layer}/${name}" => merge(t, { layer = layer, name = name }) }]...) : {}
  sales_ops = local.sales_on ? local.sales_tables.ops : {}

  # --- the state machine's parts ---
  sales_retry = [
    { ErrorEquals = ["ValueError", "KeyError"], MaxAttempts = 0 }, # a wrong input stays wrong
    { ErrorEquals = ["Lambda.TooManyRequestsException", "Lambda.ServiceException", "Lambda.AWSLambdaException",
    "Lambda.SdkClientException"], IntervalSeconds = 5, MaxAttempts = 6, BackoffRate = 2, JitterStrategy = "FULL", MaxDelaySeconds = 120 },
    { ErrorEquals = ["States.ALL"], IntervalSeconds = 5, MaxAttempts = 2, BackoffRate = 2 }, # every step can be repeated
  ]
  # step -> the state after it. A step with choices goes to its "<Step>ed?" state first.
  sales_steps = { Land = "Plan", Plan = "Planned", Silver = "Cleaned", Gold = "Balance", Balance = "Balanced", Publish = "Switched", Load = "Refresh", Refresh = "Refreshed" }
  sales_choices = {
    Planned   = { new_version = "Silver", unchanged = "Load", waiting = "Waiting" }
    Cleaned   = { cleaned = "Gold" }
    Balanced  = { balanced = "Publish" }
    Switched  = { published = "Load", moved = "Plan" }
    Refreshed = { refreshed = "Done" }
  }
  sales_definition = {
    Comment        = "Sales data: files to raw, silver and gold, balanced, then one pointer moves (ADR-0047)."
    StartAt        = "Start"
    TimeoutSeconds = 1800
    States = merge(
      { Start = { Type = "Pass", Next = "Land",
      Parameters = { "run_id.$" = "$$.Execution.Name", "started_at.$" = "$$.Execution.StartTime" } } },
      { for step, next in local.sales_steps : step => {
        Type       = "Task"
        Resource   = "arn:aws:states:::lambda:invoke"
        Parameters = { FunctionName = local.sales_fn_arn, Payload = { step = lower(step), "state.$" = "$" } }
        OutputPath = "$.Payload"
        Retry      = local.sales_retry
        Catch      = [{ ErrorEquals = ["States.ALL"], ResultPath = "$.failure", Next = "Fail" }]
        Next       = next
      } },
      # Any status not named here means a person must look: stopped, unbalanced, refused, held, superseded,
      # and needs_a_person after Refresh: the good rows are live, but new rows wait or a file was refused.
      { for name, choices in local.sales_choices : name => {
        Type    = "Choice"
        Choices = [for status, next in choices : { Variable = "$.status", StringEquals = status, Next = next }]
        Default = "NeedsAPerson"
      } },
      {
        Done    = { Type = "Succeed" }
        Waiting = { Type = "Succeed", Comment = "A file has not arrived yet: the live version stays." }
        Fail = {
          Type     = "Task"
          Resource = "arn:aws:states:::lambda:invoke"
          Parameters = { FunctionName = local.sales_fn_arn, Payload = {
          step = "fail", "state.$" = "$", "error.$" = "$.failure.Error", "cause.$" = "$.failure.Cause" } }
          Retry = [local.sales_retry[1]]
          Catch = [{ ErrorEquals = ["States.ALL"], Next = "Failed" }]
          Next  = "Failed"
        }
        Failed       = { Type = "Fail", Error = "SalesStepFailed", Cause = "A step failed after its retries. The run's record in ops/run_balance says which and why." }
        NeedsAPerson = { Type = "Fail", Error = "SalesNeedsAPerson", Cause = "A person must look: a file was refused, rows wait in quarantine, or nothing was published. The run's record in ops/run_balance says which and why." }
    })
  }
}

# --- the bucket ----------------------------------------------------------------------------------

resource "aws_s3_bucket" "sales" {
  count         = local.sales_on ? 1 : 0
  bucket        = local.sales_bucket
  force_destroy = var.force_destroy
}

resource "aws_s3_bucket_public_access_block" "sales" {
  count                   = local.sales_on ? 1 : 0
  bucket                  = aws_s3_bucket.sales[0].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "sales" {
  count  = local.sales_on ? 1 : 0
  bucket = aws_s3_bucket.sales[0].id
  rule { object_ownership = "BucketOwnerEnforced" }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "sales" {
  count  = local.sales_on ? 1 : 0
  bucket = aws_s3_bucket.sales[0].id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}

resource "aws_s3_bucket_versioning" "sales" {
  count  = local.sales_on ? 1 : 0
  bucket = aws_s3_bucket.sales[0].id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_lifecycle_configuration" "sales" {
  count  = local.sales_on ? 1 : 0
  bucket = aws_s3_bucket.sales[0].id
  rule {
    id     = "expire-old-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration { noncurrent_days = 30 }
    abort_incomplete_multipart_upload { days_after_initiation = 7 }
  }
  rule {
    id     = "expire-query-results"
    status = "Enabled"
    filter { prefix = "athena-results/" }
    expiration { days = 7 }
  }
  depends_on = [aws_s3_bucket_versioning.sales]
}

resource "aws_s3_bucket_policy" "sales" {
  count  = local.sales_on ? 1 : 0
  bucket = aws_s3_bucket.sales[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Sid = "HttpsOnly", Effect = "Deny", Principal = "*", Action = "s3:*",
      Resource = [aws_s3_bucket.sales[0].arn, "${aws_s3_bucket.sales[0].arn}/*"]
    Condition = { Bool = { "aws:SecureTransport" = "false" } } }]
  })
  depends_on = [aws_s3_bucket_public_access_block.sales]
}

# --- the catalogue and Athena --------------------------------------------------------------------

resource "aws_glue_catalog_database" "sales" {
  for_each    = local.sales_on ? local.sales_databases : {}
  name        = each.value
  description = "Sales data, ${each.key} layer (ADR-0047)."
}

# Terraform owns the tables. Their address never moves: the pipeline's last step copies the live
# version into that folder. Before the first run the folder is empty and a table has no rows.
resource "aws_glue_catalog_table" "sales" {
  for_each      = local.sales_parquet
  database_name = aws_glue_catalog_database.sales[each.value.layer].name
  name          = each.value.name
  description   = each.value.about
  table_type    = "EXTERNAL_TABLE"
  parameters    = { classification = "parquet", EXTERNAL = "TRUE" }
  storage_descriptor {
    location      = "s3://${local.sales_bucket}/live/${each.value.layer}/${each.value.name}/"
    input_format  = "org.apache.hadoop.hive.ql.io.parquet.MapredParquetInputFormat"
    output_format = "org.apache.hadoop.hive.ql.io.parquet.MapredParquetOutputFormat"
    ser_de_info { serialization_library = "org.apache.hadoop.hive.ql.io.parquet.serde.ParquetHiveSerDe" }
    dynamic "columns" {
      for_each = each.value.columns
      content {
        name    = columns.value.name
        type    = columns.value.type
        comment = try(columns.value.about, "")
      }
    }
  }
}

resource "aws_glue_catalog_table" "sales_ops" {
  for_each      = local.sales_ops
  database_name = aws_glue_catalog_database.sales["ops"].name
  name          = each.key
  description   = each.value.about
  table_type    = "EXTERNAL_TABLE"
  parameters    = { classification = "json", EXTERNAL = "TRUE" }
  storage_descriptor {
    location      = "s3://${local.sales_bucket}/ops/${each.key}/"
    input_format  = "org.apache.hadoop.mapred.TextInputFormat"
    output_format = "org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat"
    ser_de_info { serialization_library = "org.openx.data.jsonserde.JsonSerDe" }
    dynamic "columns" {
      for_each = each.value.columns
      content {
        name    = columns.value.name
        type    = columns.value.type
        comment = try(columns.value.about, "")
      }
    }
  }
}

resource "aws_athena_workgroup" "sales" {
  count         = local.sales_on ? 1 : 0
  name          = local.sales_name
  description   = "Queries on the sales tables. One query reads at most 100 MB."
  force_destroy = var.force_destroy
  configuration {
    enforce_workgroup_configuration    = true # a client cannot pick its own limit or result place
    bytes_scanned_cutoff_per_query     = 104857600
    publish_cloudwatch_metrics_enabled = false
    result_configuration {
      output_location = "s3://${local.sales_bucket}/athena-results/"
      encryption_configuration { encryption_option = "SSE_S3" }
    }
  }
}

# --- the function --------------------------------------------------------------------------------

resource "aws_cloudwatch_log_group" "sales" {
  count             = local.sales_on ? 1 : 0
  name              = "/aws/lambda/${local.sales_name}"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "sales" {
  count                = local.sales_on ? 1 : 0
  name                 = local.sales_name
  assume_role_policy   = data.aws_iam_policy_document.lambda_assume.json
  permissions_boundary = local.boundary_arn
}

# No delete right anywhere, and raw can only be added to: S3 refuses a write without If-None-Match.
resource "aws_iam_role_policy" "sales" {
  count = local.sales_on ? 1 : 0
  name  = "least-privilege"
  role  = aws_iam_role.sales[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      { Sid = "ReadTheLayers", Effect = "Allow", Action = ["s3:GetObject"],
      Resource = [for p in ["incoming", "raw", "silver", "gold", "live", "ops"] : "${aws_s3_bucket.sales[0].arn}/${p}/*"] },
      { Sid      = "AddToRawNeverReplace", Effect = "Allow", Action = ["s3:PutObject"],
        Resource = [for p in ["raw", "ops/raw_files", "ops/refused_files", "ops/arrivals", "ops/versions"] : "${aws_s3_bucket.sales[0].arn}/${p}/*"]
      Condition = { Null = { "s3:if-none-match" = "false" } } },
      { Sid = "WriteVersionsAndRecords", Effect = "Allow", Action = ["s3:PutObject"],
      Resource = [for p in ["silver", "gold", "live", "ops/run_balance", "ops/decisions"] : "${aws_s3_bucket.sales[0].arn}/${p}/*"] },
      # No s3:prefix condition, on purpose: S3 answers a missing key 404 (not 403) only to a caller who may list the bucket.
      { Sid = "ListFiles", Effect = "Allow", Action = ["s3:ListBucket"], Resource = [aws_s3_bucket.sales[0].arn] },
      { Sid = "Logs", Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"],
      Resource = ["${aws_cloudwatch_log_group.sales[0].arn}:*"] },
      ], local.shared_image_repo_arn == "" ? [] : [
      # Prod runs the image dev built, as the pipeline does (pipeline.tf).
      { Sid = "PullTheImageDevBuilt", Effect = "Allow", Action = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"],
      Resource = [local.shared_image_repo_arn] },
    ])
  })
}

resource "aws_lambda_function" "sales" {
  count         = local.sales_on ? 1 : 0
  function_name = local.sales_name
  role          = aws_iam_role.sales[0].arn
  package_type  = "Image"
  image_uri     = local.pipeline_image
  architectures = [var.pipeline_architecture]
  image_config { command = ["sales_pipeline.handler.handler"] }
  memory_size = var.sales_memory_mb
  timeout     = 300 # one step; a whole run on the sample took 6 s on a laptop
  environment {
    variables = merge({
      SALES_BUCKET     = local.sales_bucket
      PYTHONIOENCODING = "utf-8"
    }, local.warehouse_sales_env)
  }
  depends_on = [aws_cloudwatch_log_group.sales, aws_iam_role_policy.sales, aws_ecr_repository_policy.pipeline]
}

# --- the state machine and its schedule ----------------------------------------------------------

resource "aws_iam_role" "sales_sfn" {
  count = local.sales_on ? 1 : 0
  name  = "${local.sales_name}-sfn"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "states.amazonaws.com" },
    Condition = { StringEquals = { "aws:SourceAccount" = local.account_id } } }]
  })
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "sales_sfn" {
  count = local.sales_on ? 1 : 0
  name  = "invoke-the-sales-function"
  role  = aws_iam_role.sales_sfn[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Sid = "InvokeTheSalesFunction", Effect = "Allow", Action = ["lambda:InvokeFunction"],
    Resource = [local.sales_fn_arn] }]
  })
}

resource "aws_sfn_state_machine" "sales" {
  count      = local.sales_on ? 1 : 0
  name       = local.sales_name
  type       = "STANDARD"
  role_arn   = aws_iam_role.sales_sfn[0].arn
  definition = jsonencode(local.sales_definition)
  depends_on = [aws_iam_role_policy.sales_sfn]
}

resource "aws_iam_role" "sales_schedule" {
  count                = local.sales_on ? 1 : 0
  name                 = "${local.sales_name}-schedule"
  assume_role_policy   = data.aws_iam_policy_document.scheduler_assume.json
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "sales_schedule" {
  count = local.sales_on ? 1 : 0
  name  = "start-the-sales-state-machine"
  role  = aws_iam_role.sales_schedule[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Sid = "StartTheSalesRun", Effect = "Allow", Action = ["states:StartExecution"],
    Resource = [local.sales_sfn_arn] }]
  })
}

resource "aws_scheduler_schedule" "sales" {
  count                        = local.sales_on ? 1 : 0
  name                         = "${local.sales_name}-daily"
  schedule_expression          = var.sales_schedule
  schedule_expression_timezone = "UTC"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = local.sales_sfn_arn
    role_arn = aws_iam_role.sales_schedule[0].arn
    input    = jsonencode({})
  }
}

# --- the alarms ----------------------------------------------------------------------------------

# A failed step, a stopped load, new rows in quarantine, a refused file: all end the run as failed. A run that
# hits the 30-minute limit is counted by AWS under its own name, so it has its own alarm.
resource "aws_cloudwatch_metric_alarm" "sales" {
  for_each            = local.sales_on ? { failed = "ExecutionsFailed", timed-out = "ExecutionsTimedOut" } : {}
  alarm_name          = "${local.sales_name}-${each.key}"
  alarm_description   = "A sales data run needs a person: it failed, published nothing, or left rows or a file waiting. Read ops/run_balance/ (docs/runbooks/sales_pipeline.md)."
  namespace           = "AWS/States"
  metric_name         = each.value
  dimensions          = { StateMachineArn = local.sales_sfn_arn }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
}

# --- outputs (the runbook reads them) ------------------------------------------------------------

output "sales_bucket" {
  description = "Where the sales files and tables are. null when the sales pipeline is off."
  value       = local.sales_on ? aws_s3_bucket.sales[0].id : null
}

output "sales_state_machine_arn" {
  value = local.sales_on ? aws_sfn_state_machine.sales[0].arn : null
}

output "sales_databases" {
  description = "layer -> Glue database name. null when the sales pipeline is off."
  value       = local.sales_on ? local.sales_databases : null
}
