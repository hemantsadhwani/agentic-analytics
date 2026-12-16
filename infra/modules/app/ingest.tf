# Document ingestion (ADR-0038): a PDF dropped in the uploads bucket becomes chunks in the
# documents' index the chat reads. Serverless from end to end:
#
#   uploads bucket  incoming/<folder>/<file>.pdf
#        |  S3 -> EventBridge (default bus): "Object Created" / "Object Deleted"
#        v
#   EventBridge rules  aref-<env>-ingest-created, -deleted   this bucket, keys under incoming/;
#        |  each turns the S3 event into {"event", "bucket", "key"[, "size"]}
#        |  states:StartExecution (their own role)
#        v
#   state machine  aref-<env>-ingest      land -> parse (poll) -> describe (Map) -> chunk
#        |                                -> check -> index; a delete -> remove; any failure -> fail
#        |  lambda:InvokeFunction, one step per call
#        v
#   aref-<env>-ingest    the pipeline image with its own command (agentic_reporting.ingest.handler)
#        |  writes every layer's files under s3://<artifacts bucket>/docs/
#        v
#   docs/index/docs_index.sqlite      the chat reads it (an extra read grant on the chat role below)
#
# One deployable, no new image: the function runs the pipeline image, like the demand agent
# (demand.tf). So it exists only when that image exists (local.pipeline_on).
#
# Why the switch defaults to false. The deploy role cannot create state machines or EventBridge
# rules today, and the workload boundary does not let a role start an execution. The owner
# applies that bootstrap change first (docs/runbooks/ingestion.md), then sets ingest_enabled =
# true. Off, this file creates nothing, so merging it changes no plan.
#
# Why Standard, not Express. A run can wait minutes for a managed parser (Textract or Data
# Automation, polled every 5 s), and Express bills by duration. Standard bills per state
# transition: a document takes a few dozen, a fraction of a cent at this volume.
#
# Cost when idle: zero. Nothing here runs until a file lands. Lambda bills per call, Step
# Functions per transition, EventBridge's default bus carries S3 events free, the bucket bills
# for what it stores. No schedule, no provisioned concurrency.

variable "ingest_enabled" {
  description = "Create the document-ingestion pipeline (uploads bucket, function, state machine, rule). false: nothing in ingest.tf exists. Needs the pipeline image too."
  type        = bool
  default     = false
}

variable "ingest_parser" {
  description = "Who reads a PDF's layout: own (pdfplumber + pdfium in the function, no extra cost), textract (Amazon Textract, per page) or bda (Bedrock Data Automation, per page)."
  type        = string
  default     = "own"
  validation {
    condition     = contains(["own", "textract", "bda"], var.ingest_parser)
    error_message = "ingest_parser is one of own, textract, bda."
  }
}

variable "ingest_vision_model" {
  description = "Bedrock model that captions pictures and reads scanned pages. It must take image input. An id starting with apac. is a cross-region inference profile."
  type        = string
  default     = "apac.amazon.nova-lite-v1:0"
  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9.:-]+$", var.ingest_vision_model))
    error_message = "ingest_vision_model is a Bedrock model id such as amazon.nova-lite-v1:0 (or an apac. inference profile id)."
  }
}

# Two readers from different vendors (measured 16 Dec 2026): Nova Lite and Qwen3-VL never
# confirmed the same wrong scan row; two Gemma models did. Models from one vendor tend to make
# the same mistake, so a second reader from the same vendor confirms errors instead of catching them.
variable "ingest_second_model" {
  description = "Second reader of a scanned page, to confirm the first; from another vendor than ingest_vision_model. \"\": the same model reads again with a larger picture."
  type        = string
  default     = "qwen.qwen3-vl-235b-a22b"
  validation {
    condition     = var.ingest_second_model == "" || can(regex("^[a-z0-9][a-z0-9.:-]+$", var.ingest_second_model))
    error_message = "ingest_second_model is a Bedrock model id, or empty."
  }
  # The vendor is the first dotted part after an optional region prefix (apac., us., eu., ...):
  # apac.amazon.nova-lite-v1:0 -> amazon, qwen.qwen3-vl-235b-a22b -> qwen.
  validation {
    condition = (var.ingest_second_model == ""
      || (try(regex("^(?:(?:apac|us|eu|jp|au|ca|global|us-gov)[.])?([a-z0-9-]+)[.]", var.ingest_vision_model)[0], "a")
    != try(regex("^(?:(?:apac|us|eu|jp|au|ca|global|us-gov)[.])?([a-z0-9-]+)[.]", var.ingest_second_model)[0], "b")))
    error_message = "ingest_second_model must come from another vendor than ingest_vision_model (two readers from one vendor repeat each other's mistakes)."
  }
}

variable "ingest_bda_project_arn" {
  description = "Bedrock Data Automation project ARN. Required when ingest_parser = bda; otherwise empty."
  type        = string
  default     = ""
  validation {
    condition = (var.ingest_parser == "bda"
      ? can(regex("^arn:aws:bedrock:[a-z0-9-]+:[0-9]{12}:data-automation-project/[A-Za-z0-9-]+$", var.ingest_bda_project_arn))
    : var.ingest_bda_project_arn == "")
    error_message = "With ingest_parser = bda, give a data-automation-project ARN; with any other parser, leave it empty."
  }
}

variable "ingest_bda_profile_arn" {
  description = "Bedrock Data Automation profile ARN (which regions may run the job). Required when ingest_parser = bda; otherwise empty."
  type        = string
  default     = ""
  validation {
    condition = (var.ingest_parser == "bda"
      ? can(regex("^arn:aws:bedrock:[a-z0-9-]+:[0-9]{12}:data-automation-profile/[A-Za-z0-9.:-]+$", var.ingest_bda_profile_arn))
    : var.ingest_bda_profile_arn == "")
    error_message = "With ingest_parser = bda, give a data-automation-profile ARN; with any other parser, leave it empty."
  }
}

variable "ingest_memory_mb" {
  description = "Ingest function memory. Rendering pages and rebuilding the index run here; 2,048 MB is a little over one CPU."
  type        = number
  default     = 2048
  validation {
    condition     = var.ingest_memory_mb >= 1024 && var.ingest_memory_mb <= 10240 && floor(var.ingest_memory_mb) == var.ingest_memory_mb
    error_message = "ingest_memory_mb is a whole number of MB from 1024 to 10240."
  }
}

variable "ingest_timeout_seconds" {
  description = "Ingest function timeout per step (Lambda's maximum is 900). The state machine as a whole stops at 1,800 s."
  type        = number
  default     = 300
  validation {
    condition     = var.ingest_timeout_seconds >= 30 && var.ingest_timeout_seconds <= 900 && floor(var.ingest_timeout_seconds) == var.ingest_timeout_seconds
    error_message = "ingest_timeout_seconds is a whole number from 30 to 900."
  }
}

variable "ingest_map_concurrency" {
  description = "Model calls the describe step runs at once for one document (the Map's MaxConcurrency). Kept low: Bedrock throttles per account."
  type        = number
  default     = 4
  validation {
    condition     = var.ingest_map_concurrency >= 1 && var.ingest_map_concurrency <= 40 && floor(var.ingest_map_concurrency) == var.ingest_map_concurrency
    error_message = "ingest_map_concurrency is a whole number from 1 to 40."
  }
}

variable "ingest_embed_model" {
  description = "Embedding model the index is built with. The code's EMBEDDER=titan is amazon.titan-embed-text-v2:0, and the chat embeds questions with the same (var.embed_model): change all three together."
  type        = string
  default     = "amazon.titan-embed-text-v2:0"
  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9.:-]+$", var.ingest_embed_model))
    error_message = "ingest_embed_model is a Bedrock model id such as amazon.titan-embed-text-v2:0."
  }
}

locals {
  ingest_on      = var.ingest_enabled && local.pipeline_on
  ingest_name    = "${local.name}-ingest"
  ingest_prefix  = "incoming/"                               # specs/documents.yaml, source of kind ingested
  ingest_store   = "s3://${aws_s3_bucket.artifacts.id}/docs" # every layer's files; the chat reads docs/index/
  ingest_fn_arn  = local.ingest_on ? aws_lambda_function.ingest[0].arn : ""
  ingest_sfn_arn = local.ingest_on ? aws_sfn_state_machine.ingest[0].arn : ""

  # Bedrock grants. An "apac." id is a cross-region inference profile: the call names the profile
  # in this account and region, and Bedrock may run it on the foundation model in any APAC region
  # the profile lists, so both are granted. Any other id is a foundation model in this region.
  ingest_apac_regions = ["ap-south-1", "ap-southeast-1", "ap-southeast-2", "ap-northeast-1",
  "ap-northeast-2", "ap-northeast-3"]
  ingest_models = distinct(compact([var.ingest_vision_model, var.ingest_second_model, var.ingest_embed_model]))
  ingest_model_arns = flatten([for m in local.ingest_models : startswith(m, "apac.")
    ? concat(["arn:aws:bedrock:${local.region}:${local.account_id}:inference-profile/${m}"],
    [for r in local.ingest_apac_regions : "arn:aws:bedrock:${r}::foundation-model/${trimprefix(m, "apac.")}"])
  : ["arn:aws:bedrock:${local.region}::foundation-model/${m}"]])

  # --- the state machine's parts ---
  # The function raises named errors (agentic_reporting/ingest/handler.py); Step Functions
  # matches the exception's class name. Order matters: the first retrier that names the error
  # wins, and States.ALL must come last.
  ingest_retry = [
    # a refusal or a parse that cannot work: never retried, straight to the fail step
    { ErrorEquals = ["Rejected", "ParseFailed", "IndexRejected", "ValueError"], MaxAttempts = 0 },
    # someone else is busy (Bedrock throttles, the index lost a race, Lambda is short of room):
    # wait and try again, longer each time, with jitter so parallel items do not retry together
    { ErrorEquals = ["Throttled", "IndexBusy", "ThrottlingException", "Lambda.TooManyRequestsException",
      "Lambda.ServiceException", "Lambda.AWSLambdaException", "Lambda.SdkClientException"],
    IntervalSeconds = 5, MaxAttempts = 6, BackoffRate = 2, JitterStrategy = "FULL", MaxDelaySeconds = 120 },
    # anything else: twice more (every step is idempotent, so a retry is always safe)
    { ErrorEquals = ["States.ALL"], IntervalSeconds = 3, MaxAttempts = 2, BackoffRate = 2 },
  ]
  # The failure is added to the state under $.failure, so the fail step still sees doc_id and sha
  # (when Land itself failed there is no doc_id yet; the fail step handles a state without one).
  ingest_catch = [{ ErrorEquals = ["States.ALL"], ResultPath = "$.failure", Next = "Fail" }]

  # One Lambda task: the step's payload in, the function's answer out (OutputPath drops the
  # invoke metadata, so the next step gets exactly what the handler returned).
  ingest_task = {
    Type       = "Task"
    Resource   = "arn:aws:states:::lambda:invoke"
    OutputPath = "$.Payload"
    Retry      = local.ingest_retry
    Catch      = local.ingest_catch
  }
  ingest_step = { for s in ["parse", "describe_plan", "describe_merge", "chunk", "check", "index"] :
    s => { FunctionName = local.ingest_fn_arn, Payload = { step = s, "state.$" = "$" } }
  }

  ingest_definition = {
    Comment        = "Document ingestion: one PDF from the uploads bucket into the documents' index (ADR-0038)."
    StartAt        = "Route"
    TimeoutSeconds = 1800
    States = {
      Route = {
        Type    = "Choice"
        Choices = [{ Variable = "$.event", StringEquals = "deleted", Next = "Remove" }]
        Default = "Land"
      }
      Land = merge(local.ingest_task, {
        Parameters = { FunctionName = local.ingest_fn_arn, Payload = {
        step = "land", "bucket.$" = "$.bucket", "key.$" = "$.key", "size.$" = "$.size" } }
        Next = "Changed"
      })
      Changed = {
        Type    = "Choice"
        Choices = [{ Variable = "$.status", StringEquals = "unchanged", Next = "Unchanged" }]
        Default = "Parse"
      }
      Unchanged = { Type = "Succeed", Comment = "The same file was already indexed: nothing to do." }
      Parse     = merge(local.ingest_task, { Parameters = local.ingest_step["parse"], Next = "Parsed" })
      Parsed = {
        Type    = "Choice"
        Choices = [{ Variable = "$.pending", BooleanEquals = true, Next = "WaitForParser" }]
        Default = "DescribePlan"
      }
      # A managed parser works on its own; the function asks again after a pause and costs
      # nothing in between (the handler gives up after PARSE_POLLS asks).
      WaitForParser = { Type = "Wait", Seconds = 5, Next = "Parse" }
      DescribePlan  = merge(local.ingest_task, { Parameters = local.ingest_step["describe_plan"], Next = "Describe" })
      # One model call per item, a few at once. Each iteration gets the document's name and hash
      # and its own item, not the whole state. A failure inside reaches the Map, whose Catch
      # sends it to the fail step (an iteration cannot jump outside the Map).
      Describe = {
        Type           = "Map"
        ItemsPath      = "$.items"
        MaxConcurrency = var.ingest_map_concurrency
        ItemSelector = {
          step     = "describe_item"
          state    = { "doc_id.$" = "$.doc_id", "sha.$" = "$.sha" }
          "item.$" = "$$.Map.Item.Value"
        }
        ItemProcessor = {
          ProcessorConfig = { Mode = "INLINE" }
          StartAt         = "DescribeItem"
          States = {
            DescribeItem = {
              Type       = "Task"
              Resource   = "arn:aws:states:::lambda:invoke"
              Parameters = { FunctionName = local.ingest_fn_arn, "Payload.$" = "$" }
              OutputPath = "$.Payload"
              Retry      = local.ingest_retry
              End        = true
            }
          }
        }
        ResultPath = "$.results" # describe_merge reads state.results
        Catch      = local.ingest_catch
        Next       = "DescribeMerge"
      }
      DescribeMerge = merge(local.ingest_task, { Parameters = local.ingest_step["describe_merge"], Next = "Chunk" })
      Chunk         = merge(local.ingest_task, { Parameters = local.ingest_step["chunk"], Next = "Check" })
      Check         = merge(local.ingest_task, { Parameters = local.ingest_step["check"], Next = "Index" })
      Index         = merge(local.ingest_task, { Parameters = local.ingest_step["index"], Next = "Indexed" })
      Indexed       = { Type = "Succeed" }
      Remove = merge(local.ingest_task, {
        Parameters = { FunctionName = local.ingest_fn_arn, Payload = { step = "remove", "bucket.$" = "$.bucket", "key.$" = "$.key" } }
        Next       = "Removed"
      })
      Removed = { Type = "Succeed" }
      # Writes the failure on the document's record (the previous version stays in the index).
      # Retried only when Lambda itself was busy; if it still fails, the run fails.
      Fail = {
        Type     = "Task"
        Resource = "arn:aws:states:::lambda:invoke"
        Parameters = { FunctionName = local.ingest_fn_arn, Payload = {
        step = "fail", "state.$" = "$", "error.$" = "$.failure.Error", "cause.$" = "$.failure.Cause" } }
        OutputPath = "$.Payload"
        Retry = [{ ErrorEquals = ["Lambda.TooManyRequestsException", "Lambda.ServiceException",
          "Lambda.AWSLambdaException", "Lambda.SdkClientException"],
        IntervalSeconds = 5, MaxAttempts = 6, BackoffRate = 2, JitterStrategy = "FULL", MaxDelaySeconds = 120 }]
        Catch = [{ ErrorEquals = ["States.ALL"], Next = "Failed" }]
        Next  = "Outcome"
      }
      Outcome = {
        Type    = "Choice"
        Choices = [{ Variable = "$.status", StringEquals = "rejected", Next = "RejectedFile" }]
        Default = "Failed"
      }
      RejectedFile = {
        Type    = "Succeed"
        Comment = "A refused upload is an answer, not an outage: the record says why, and no alarm fires."
      }
      Failed = { Type = "Fail", Error = "IngestFailed", Cause = "A step failed after its retries; the document's record and the function's log say which and why." }
    }
  }
}

# --- the uploads bucket ------------------------------------------------------------------------

# Private, encrypted, HTTPS only, like the artifacts bucket (artifacts.tf). Versioned, so an
# overwritten or deleted upload can be restored for 30 days.
resource "aws_s3_bucket" "ingest" {
  count         = local.ingest_on ? 1 : 0
  bucket        = "${local.name}-docs-${local.account_id}"
  force_destroy = var.force_destroy
}

resource "aws_s3_bucket_public_access_block" "ingest" {
  count                   = local.ingest_on ? 1 : 0
  bucket                  = aws_s3_bucket.ingest[0].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "ingest" {
  count  = local.ingest_on ? 1 : 0
  bucket = aws_s3_bucket.ingest[0].id
  rule { object_ownership = "BucketOwnerEnforced" }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "ingest" {
  count  = local.ingest_on ? 1 : 0
  bucket = aws_s3_bucket.ingest[0].id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}

resource "aws_s3_bucket_versioning" "ingest" {
  count  = local.ingest_on ? 1 : 0
  bucket = aws_s3_bucket.ingest[0].id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_lifecycle_configuration" "ingest" {
  count  = local.ingest_on ? 1 : 0
  bucket = aws_s3_bucket.ingest[0].id
  rule {
    id     = "expire-old-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration { noncurrent_days = 30 }
    abort_incomplete_multipart_upload { days_after_initiation = 7 }
  }
  depends_on = [aws_s3_bucket_versioning.ingest]
}

resource "aws_s3_bucket_policy" "ingest" {
  count  = local.ingest_on ? 1 : 0
  bucket = aws_s3_bucket.ingest[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "HttpsOnly"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.ingest[0].arn, "${aws_s3_bucket.ingest[0].arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
  depends_on = [aws_s3_bucket_public_access_block.ingest]
}

# Every object event of this bucket goes to EventBridge's default bus. The rule below picks the
# ones under incoming/; S3 sends them whether or not a rule listens, at no charge.
resource "aws_s3_bucket_notification" "ingest" {
  count       = local.ingest_on ? 1 : 0
  bucket      = aws_s3_bucket.ingest[0].id
  eventbridge = true
}

# --- the function ------------------------------------------------------------------------------

resource "aws_cloudwatch_log_group" "ingest" {
  count             = local.ingest_on ? 1 : 0
  name              = "/aws/lambda/${local.ingest_name}"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "ingest" {
  count                = local.ingest_on ? 1 : 0
  name                 = local.ingest_name
  assume_role_policy   = data.aws_iam_policy_document.lambda_assume.json
  permissions_boundary = local.boundary_arn
}

# jsonencode, not a policy-document data source, as in demand.tf: every value is known at plan.
resource "aws_iam_role_policy" "ingest" {
  count = local.ingest_on ? 1 : 0
  name  = "least-privilege"
  role  = aws_iam_role.ingest[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      { Sid = "ReadUploads", Effect = "Allow", Action = ["s3:GetObject"],
      Resource = ["${aws_s3_bucket.ingest[0].arn}/${local.ingest_prefix}*"] },
      { Sid = "DocsWorkspace", Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
      Resource = ["${aws_s3_bucket.artifacts.arn}/docs/*"] },
      # No s3:prefix condition, on purpose: S3 answers a missing key 404 (not 403) only to a caller who may list the bucket unconditioned.
      { Sid = "TellMissingFromDenied", Effect = "Allow", Action = ["s3:ListBucket"],
      Resource = [aws_s3_bucket.artifacts.arn] },
      # The value names for the chunks' product stamps.
      { Sid = "ReadWarehouse", Effect = "Allow", Action = ["s3:GetObject"],
      Resource = ["${aws_s3_bucket.artifacts.arn}/${var.data_key}"] },
      { Sid = "VisionAndEmbeddingModels", Effect = "Allow", Action = ["bedrock:InvokeModel"], # Converse is authorised as InvokeModel
      Resource = local.ingest_model_arns },
      { Sid = "Logs", Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"],
      Resource = ["${aws_cloudwatch_log_group.ingest[0].arn}:*"] },
      ],
      # Textract's async document actions have no resource type: "*" is the only form AWS takes.
      var.ingest_parser == "textract" ? [
        { Sid = "TextractAnalysis", Effect = "Allow",
        Action = ["textract:StartDocumentAnalysis", "textract:GetDocumentAnalysis"], Resource = ["*"] },
      ] : [],
      var.ingest_parser == "bda" ? [
        { Sid = "DataAutomationStart", Effect = "Allow", Action = ["bedrock:InvokeDataAutomationAsync"],
        Resource = [var.ingest_bda_project_arn, var.ingest_bda_profile_arn] },
        { Sid = "DataAutomationStatus", Effect = "Allow", Action = ["bedrock:GetDataAutomationStatus"],
        Resource = ["arn:aws:bedrock:${local.region}:${local.account_id}:data-automation-invocation/*"] },
      ] : [],
    )
  })
}

resource "aws_lambda_function" "ingest" {
  count         = local.ingest_on ? 1 : 0
  function_name = local.ingest_name
  role          = aws_iam_role.ingest[0].arn
  package_type  = "Image"
  image_uri     = local.pipeline_image        # the pipeline's image: same tag in dev, same digest in prod
  architectures = [var.pipeline_architecture] # it must match the image
  image_config { command = ["agentic_reporting.ingest.handler.handler"] }
  memory_size = var.ingest_memory_mb
  timeout     = var.ingest_timeout_seconds
  ephemeral_storage { size = 1024 } # /tmp: the warehouse copy, the PDF, page pictures, the index
  environment {
    variables = {
      INGEST_STORE           = local.ingest_store
      ARTIFACTS_BUCKET       = aws_s3_bucket.artifacts.id
      DATA_KEY               = var.data_key # the same warehouse file the pipeline reads
      INGEST_PARSER          = var.ingest_parser
      INGEST_VISION_MODEL    = var.ingest_vision_model
      INGEST_SECOND_MODEL    = var.ingest_second_model
      INGEST_BDA_PROJECT_ARN = var.ingest_bda_project_arn
      INGEST_BDA_PROFILE_ARN = var.ingest_bda_profile_arn
      EMBEDDER               = "titan" # must equal the chat's embedder, or the index cannot be searched
      PYTHONIOENCODING       = "utf-8"
      ANTHROPIC_API_KEY      = "" # never the Anthropic API from here
    }
  }
  depends_on = [aws_cloudwatch_log_group.ingest, aws_iam_role_policy.ingest,
  aws_ecr_repository_policy.pipeline, aws_iam_role_policy.ingest_pull_shared]
}

# Prod runs dev's image: the role side of the pull, as for the pipeline and the demand agent.
# The repository side needs no change: aref-prod-ingest matches aref-prod-* (pipeline.tf, ecr_pull).
resource "aws_iam_role_policy" "ingest_pull_shared" {
  count = local.ingest_on && local.shared_image_repo_arn != "" ? 1 : 0
  name  = "pull-the-shared-image"
  role  = aws_iam_role.ingest[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Sid = "PullTheImageDevBuilt", Effect = "Allow",
      Action = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"],
    Resource = [local.shared_image_repo_arn] }]
  })
}

# --- the state machine -------------------------------------------------------------------------

# No CloudWatch logging for the state machine, on purpose. A Standard workflow keeps each
# execution's full history for 90 days by itself, every step's own log is in the function's
# log group, and the alarm below watches failures. Delivering to CloudWatch would need eight
# logs:*LogDelivery / resource-policy actions on "*" in the permission boundary: more than this
# feature should ask for.

resource "aws_iam_role" "ingest_sfn" {
  count = local.ingest_on ? 1 : 0
  name  = "${local.ingest_name}-sfn"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole",
      Principal = { Service = "states.amazonaws.com" },
    Condition = { StringEquals = { "aws:SourceAccount" = local.account_id } } }]
  })
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "ingest_sfn" {
  count = local.ingest_on ? 1 : 0
  name  = "invoke-the-ingest-function"
  role  = aws_iam_role.ingest_sfn[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "InvokeTheIngestFunction", Effect = "Allow", Action = ["lambda:InvokeFunction"],
      Resource = [local.ingest_fn_arn, "${local.ingest_fn_arn}:*"] },
    ]
  })
}

resource "aws_sfn_state_machine" "ingest" {
  count      = local.ingest_on ? 1 : 0
  name       = local.ingest_name
  type       = "STANDARD"
  role_arn   = aws_iam_role.ingest_sfn[0].arn
  definition = jsonencode(local.ingest_definition)
  depends_on = [aws_iam_role_policy.ingest_sfn]
}

# --- the trigger -------------------------------------------------------------------------------

# Two rules, each handing the state machine a small input of its own: {"event", "bucket",
# "key"[, "size"]}. So the state machine never reads S3's event shape ($.detail-type).
#
# Only a person's delete takes a document out of the index. Versioning is on, and the lifecycle
# rule that expires old versions also sends "Object Deleted" (deletion-type "Permanently
# Deleted") for a file that still exists. A delete by a person leaves a delete marker
# ("Delete Marker Created"), so the deleted rule listens to that one only.
#
# In an input template a placeholder inside quotes becomes a JSON string (EventBridge escapes
# it); size is left unquoted, so it stays a number.
locals {
  ingest_events = {
    created = {
      detail_type = "Object Created"
      detail      = {}
      paths = { bucket = "$.detail.bucket.name", key = "$.detail.object.key",
      size = "$.detail.object.size" }
      template = "{\"event\":\"created\",\"bucket\":\"<bucket>\",\"key\":\"<key>\",\"size\":<size>}"
    }
    deleted = {
      detail_type = "Object Deleted"
      detail      = { "deletion-type" = ["Delete Marker Created"] }
      paths       = { bucket = "$.detail.bucket.name", key = "$.detail.object.key" }
      template    = "{\"event\":\"deleted\",\"bucket\":\"<bucket>\",\"key\":\"<key>\"}"
    }
  }
}

resource "aws_cloudwatch_event_rule" "ingest" {
  for_each    = local.ingest_on ? local.ingest_events : {}
  name        = "${local.ingest_name}-${each.key}"
  description = "An S3 \"${each.value.detail_type}\" under incoming/ in the uploads bucket starts the ingestion state machine."
  event_pattern = jsonencode({
    source        = ["aws.s3"]
    "detail-type" = [each.value.detail_type]
    detail = merge({
      bucket = { name = [aws_s3_bucket.ingest[0].id] }
      object = { key = [{ prefix = local.ingest_prefix }] }
    }, each.value.detail)
  })
}

resource "aws_iam_role" "ingest_events" {
  count = local.ingest_on ? 1 : 0
  name  = "${local.ingest_name}-events"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole",
      Principal = { Service = "events.amazonaws.com" },
    Condition = { StringEquals = { "aws:SourceAccount" = local.account_id } } }]
  })
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "ingest_events" {
  count = local.ingest_on ? 1 : 0
  name  = "start-the-ingest-state-machine"
  role  = aws_iam_role.ingest_events[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Sid = "StartIngestion", Effect = "Allow", Action = ["states:StartExecution"],
    Resource = [local.ingest_sfn_arn] }]
  })
}

resource "aws_cloudwatch_event_target" "ingest" {
  for_each  = aws_cloudwatch_event_rule.ingest
  rule      = each.value.name
  target_id = "ingest-state-machine"
  arn       = local.ingest_sfn_arn
  role_arn  = aws_iam_role.ingest_events[0].arn
  input_transformer {
    input_paths    = local.ingest_events[each.key].paths
    input_template = local.ingest_events[each.key].template
  }
}

# --- the chat reads the documents' index --------------------------------------------------------

# An extra inline policy on the chat role (api.tf stays as it is): the index file and its
# manifest, nothing else under docs/. The chat role already lists the bucket (api.tf,
# TellMissingFromDenied); this listing is limited to the index for when that grant goes.
resource "aws_iam_role_policy" "chat_docs_index" {
  count = local.ingest_on ? 1 : 0
  name  = "read-the-documents-index"
  role  = aws_iam_role.chat.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "ReadTheDocumentsIndex", Effect = "Allow", Action = ["s3:GetObject"],
      Resource = ["${aws_s3_bucket.artifacts.arn}/docs/index/*"] },
      { Sid      = "ListTheDocumentsIndex", Effect = "Allow", Action = ["s3:ListBucket"],
        Resource = [aws_s3_bucket.artifacts.arn],
      Condition = { StringLike = { "s3:prefix" = ["docs/index/*"] } } },
    ]
  })
}

# --- the alarm ---------------------------------------------------------------------------------

# A run that ended in Failed (a refused upload ends in RejectedFile, a success, and is not
# counted). Same topic as the module's other alarms (alarms.tf).
resource "aws_cloudwatch_metric_alarm" "ingest_failed" {
  count               = local.ingest_on ? 1 : 0
  alarm_name          = "${local.ingest_name}-failed"
  alarm_description   = "A document ingestion run failed after its retries. Read the document's record (docs/records/) and the function's log."
  namespace           = "AWS/States"
  metric_name         = "ExecutionsFailed"
  dimensions          = { StateMachineArn = local.ingest_sfn_arn }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching" # no uploads is not a failure
  alarm_actions       = [aws_sns_topic.alarms.arn]
}

# --- outputs (the deploy steps and the runbook read them) --------------------------------------------

output "ingest_bucket" {
  description = "Where users upload: incoming/<folder>/<file>.pdf. null when ingestion is off."
  value       = local.ingest_on ? aws_s3_bucket.ingest[0].id : null
}

output "ingest_state_machine_arn" {
  value = local.ingest_on ? aws_sfn_state_machine.ingest[0].arn : null
}

output "ingest_function" {
  description = "The ingest function; the deploy may call it with {\"check\": \"imports\"}. null when off."
  value       = local.ingest_on ? aws_lambda_function.ingest[0].function_name : null
}
