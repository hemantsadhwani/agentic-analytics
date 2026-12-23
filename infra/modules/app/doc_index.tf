# The document index in Amazon S3 Vectors (ADR-0041): who may use it.
#
# The bucket and its index are made and filled by infra/document_index.py, before the plan, in every
# deploy: the AWS provider this stack is pinned to (~> 5) has no S3 Vectors resources, as with the graph
# (graph.tf). Terraform owns the names and the rights.
#
# Two kinds of user, on this one bucket's indexes only:
#   the chat      reads (search, and list for the checks)
#   the ingest    reads and writes (ingest.tf): one uploaded document is one part of the index
# Reading a chunk's text and filtering by who may read it need s3vectors:GetVectors beside QueryVectors.
#
# Cost when idle: the storage, under a cent a month at this size.

locals {
  doc_index_bucket = "${local.name}-vectors-${local.account_id}"
  doc_index_arn    = "arn:aws:s3vectors:${local.region}:${local.account_id}:bucket/${local.doc_index_bucket}/index/*"
  doc_index_read   = ["s3vectors:QueryVectors", "s3vectors:GetVectors", "s3vectors:ListVectors", "s3vectors:GetIndex"]
}

# One policy, under the name its first version had (it read an index file in S3), so a deploy and a
# rollback both change it in place: the plan guard refuses deletes. count = 1 keeps its address, [0].
resource "aws_iam_role_policy" "chat_docs_index" {
  count = 1
  name  = "read-the-documents-index"
  role  = aws_iam_role.chat.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "SearchTheDocumentIndex", Effect = "Allow", Action = local.doc_index_read, Resource = [local.doc_index_arn] },
    ]
  })
}
