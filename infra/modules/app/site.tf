# The page: a private bucket that only this environment's CloudFront distribution can read.
resource "aws_s3_bucket" "site" {
  bucket        = "${local.name}-site-${local.account_id}"
  force_destroy = var.force_destroy
}

resource "aws_s3_bucket_public_access_block" "site" {
  bucket                  = aws_s3_bucket.site.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "site" {
  bucket = aws_s3_bucket.site.id
  rule { object_ownership = "BucketOwnerEnforced" }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "site" {
  bucket = aws_s3_bucket.site.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}

data "aws_iam_policy_document" "site" {
  statement {
    sid       = "CloudFrontReadOnly"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.site.arn}/*"]
    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.site.arn]
    }
  }
}

resource "aws_s3_bucket_policy" "site" {
  bucket     = aws_s3_bucket.site.id
  policy     = data.aws_iam_policy_document.site.json
  depends_on = [aws_s3_bucket_public_access_block.site]
}

# The page's files are uploaded by the deploy workflow, not by Terraform (ADR-0031): Vite names
# each build's files by their content hash, so as Terraform objects every build would plan the old
# names as deletes, and the plan guard (infra/plan_guard.py) stops any delete. The upload is
# infra/site_upload.py: hashed assets first (cached for a year), then the root files, index.html
# last, nothing deleted. config.json stays here (web.tf): it is generated per environment.
#
# The objects Terraform made from infra/site/ leave its state WITHOUT being deleted: the plan
# shows them as "forget", the guard lets that through and lists them, and the old page keeps
# working until the new index.html replaces it. Keep this block: in a state that never had them
# it does nothing, and it stops an old state from planning their deletion.
removed {
  from = aws_s3_object.site
  lifecycle {
    destroy = false
  }
}
