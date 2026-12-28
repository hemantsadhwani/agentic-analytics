# The artifacts bucket: the warehouse (data/), the forecast store and its run files (forecast/),
# and build inputs (build/). Private, versioned, encrypted, HTTPS only.
#
# Versioned: a new forecast store never destroys the old one; the old version stays for
# var.noncurrent_version_days, so a bad run can be rolled back by restoring a version.

resource "aws_s3_bucket" "artifacts" {
  bucket        = "${local.name}-artifacts-${local.account_id}"
  force_destroy = var.force_destroy # dev: destroy deletes every object version first
}

resource "aws_s3_bucket_public_access_block" "artifacts" {
  bucket                  = aws_s3_bucket.artifacts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  rule { object_ownership = "BucketOwnerEnforced" }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = local.full_size ? "aws:kms" : "AES256" # full size: our own key (capacity.tf)
      kms_master_key_id = local.own_key_arn
    }
    bucket_key_enabled = local.full_size # one key request for many objects
  }
}

resource "aws_s3_bucket_versioning" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_lifecycle_configuration" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  rule {
    id     = "expire-old-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration { noncurrent_days = var.noncurrent_version_days }
    abort_incomplete_multipart_upload { days_after_initiation = 7 }
  }
  # A long investigation's large results go with its record (long.yaml keep_days). Always here, also while
  # the feature is off: files written before it was switched off must still end (ADR-0049).
  rule {
    id     = "expire-long-investigations"
    status = "Enabled"
    filter { prefix = local.long_files }
    expiration { days = 90 }
  }
  # The working files of the learning runs hold words people typed (learning.tf, ADR-0046).
  dynamic "rule" {
    for_each = local.learning_on ? [90] : []
    content {
      id     = "expire-the-learning-runs"
      status = "Enabled"
      filter { prefix = "learning/runs/" }
      expiration { days = rule.value }
    }
  }
  depends_on = [aws_s3_bucket_versioning.artifacts]
}

data "aws_iam_policy_document" "artifacts" {
  statement {
    sid       = "HttpsOnly"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.artifacts.arn, "${aws_s3_bucket.artifacts.arn}/*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "artifacts" {
  bucket     = aws_s3_bucket.artifacts.id
  policy     = data.aws_iam_policy_document.artifacts.json
  depends_on = [aws_s3_bucket_public_access_block.artifacts]
}
