# GitHub OIDC: a workflow logs in to AWS with a short-lived token, never a stored key.
# GitHub signs a token that says which repository and branch (or environment) the job runs for;
# AWS checks the signature and the two claims below, then hands out one-hour credentials for
# ONE role, aref-deploy.

locals {
  github_url = "https://token.actions.githubusercontent.com"
  # The only two subjects that may take the role on:
  #   <repo>:ref:refs/heads/main     a job on main with no environment (build, dev)
  #   <repo>:environment:prod        a job in the "prod" environment, which waits for a reviewer
  # A job that names an environment gets the environment form, never the branch form (GitHub docs).
  github_subjects = [
    "${var.github_subject}:ref:refs/heads/${var.deploy_branch}",
    "${var.github_subject}:environment:${var.prod_environment}",
  ]
  oidc_provider_arn = (var.create_oidc_provider ? aws_iam_openid_connect_provider.github[0].arn
  : data.aws_iam_openid_connect_provider.github[0].arn)
}

resource "aws_iam_openid_connect_provider" "github" {
  count          = var.create_oidc_provider ? 1 : 0
  url            = local.github_url
  client_id_list = ["sts.amazonaws.com"] # the "aud" claim configure-aws-credentials asks for
  # No thumbprint: AWS trusts GitHub's certificate authority itself (configure-aws-credentials README).
}

data "aws_iam_openid_connect_provider" "github" {
  count = var.create_oidc_provider ? 0 : 1
  url   = local.github_url
}

data "aws_iam_policy_document" "github_trust" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [local.oidc_provider_arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals" # exact: no other repository, branch, fork or pull request
      variable = "token.actions.githubusercontent.com:sub"
      values   = local.github_subjects
    }
  }
}

# --- the workload boundary: the ceiling for every role the app module makes ----------------
# The deploy role may create or change an aref-dev-* / aref-prod-* role only if that role wears
# this boundary (deploy_policy.json.tftpl), and it may never edit or remove the boundary.
resource "aws_iam_policy" "workload_boundary" {
  name        = local.boundary_name
  description = "Ceiling for every aref-dev-* and aref-prod-* role: this product's resources only."
  policy = templatefile("${path.module}/boundary.json.tftpl", {
    account_id = local.account_id
    region     = var.region
  })
}

# --- the deploy role ------------------------------------------------------------------------
resource "aws_iam_role" "deploy" {
  name                 = "aref-deploy"
  description          = "GitHub Actions deploys of agentic-reporting (dev and prod) by OIDC."
  assume_role_policy   = data.aws_iam_policy_document.github_trust.json
  max_session_duration = 3600
}

resource "aws_iam_role_policy" "deploy" {
  name = "aref-deploy"
  role = aws_iam_role.deploy.id
  policy = templatefile("${path.module}/deploy_policy.json.tftpl", {
    account_id    = local.account_id
    region        = var.region
    state_bucket  = local.state_bucket
    boundary_name = local.boundary_name
    embed_model   = var.embed_model
  })
}

# Bedrock Guardrails (ADR-0034): create and manage only guardrails tagged project=agentic-ref.
# A managed policy of its own: the inline policy above is close to IAM's 10,240-character limit.
# The ARN carries a generated id, never a name, so the tag is the guard; no UntagResource.
resource "aws_iam_policy" "deploy_guardrails" {
  name        = "aref-deploy-guardrails"
  description = "aref-deploy: Bedrock guardrails tagged project=agentic-ref only (ADR-0034)."
  policy = templatefile("${path.module}/guardrail_policy.json.tftpl", {
    account_id = local.account_id
    region     = var.region
  })
}

resource "aws_iam_role_policy_attachment" "deploy_guardrails" {
  role       = aws_iam_role.deploy.name
  policy_arn = aws_iam_policy.deploy_guardrails.arn
}

# The document index in Amazon S3 Vectors (ADR-0041): infra/document_index.py makes the bucket and the
# index of each environment and fills them, before the deploy's plan. No delete rights: a deploy never
# removes an index. A managed policy of its own, for the same length limit.
resource "aws_iam_policy" "deploy_document_index" {
  name        = "aref-deploy-document-index"
  description = "aref-deploy: the S3 Vectors buckets aref-dev-* and aref-prod-* and their indexes (ADR-0041)."
  policy = templatefile("${path.module}/document_index_policy.json.tftpl", {
    account_id = local.account_id
    region     = var.region
  })
}

resource "aws_iam_role_policy_attachment" "deploy_document_index" {
  role       = aws_iam_role.deploy.name
  policy_arn = aws_iam_policy.deploy_document_index.arn
}

# Secrets Manager (infra/modules/app/secrets.tf): only secrets named aref-dev-* and aref-prod-*.
# A managed policy of its own, for the same length limit.
resource "aws_iam_policy" "deploy_secrets" {
  name        = "aref-deploy-secrets"
  description = "aref-deploy: the secrets aref-dev-* and aref-prod-* (ADR-0044)."
  policy = templatefile("${path.module}/secrets_policy.json.tftpl", {
    account_id = local.account_id
    region     = var.region
  })
}

resource "aws_iam_role_policy_attachment" "deploy_secrets" {
  role       = aws_iam_role.deploy.name
  policy_arn = aws_iam_policy.deploy_secrets.arn
}

# The sales tables (infra/modules/app/sales.tf): Glue databases aref_dev_sales_* and aref_prod_sales_*,
# Athena workgroups aref-dev-* and aref-prod-*. Making the tables only: no right to run a query.
resource "aws_iam_policy" "deploy_sales" {
  name        = "aref-deploy-sales"
  description = "aref-deploy: the sales databases and tables in Glue, and their Athena workgroups (ADR-0047)."
  policy = templatefile("${path.module}/sales_policy.json.tftpl", {
    account_id = local.account_id
    region     = var.region
  })
}

resource "aws_iam_role_policy_attachment" "deploy_sales" {
  role       = aws_iam_role.deploy.name
  policy_arn = aws_iam_policy.deploy_sales.arn
}

# The virus scan of uploads (infra/modules/app/screening.tf, ADR-0048): GuardDuty malware
# protection plans tagged project=agentic-ref only. Their ARN carries a generated id, never a
# name, so the tag is the guard. A managed policy of its own, for the same length limit.
resource "aws_iam_policy" "deploy_malware_scan" {
  name        = "aref-deploy-malware-scan"
  description = "aref-deploy: GuardDuty malware protection plans tagged project=agentic-ref only (ADR-0048)."
  policy = templatefile("${path.module}/malware_scan_policy.json.tftpl", {
    account_id = local.account_id
    region     = var.region
  })
}

resource "aws_iam_role_policy_attachment" "deploy_malware_scan" {
  role       = aws_iam_role.deploy.name
  policy_arn = aws_iam_policy.deploy_malware_scan.arn
}

# The sales warehouse (infra/modules/app/warehouse.tf): Aurora DSQL clusters that carry this project's tag.
# A cluster's id is random, so the tag is what limits it. No right to sign in to a database.
resource "aws_iam_policy" "deploy_warehouse" {
  name        = "aref-deploy-warehouse"
  description = "aref-deploy: the Aurora DSQL clusters tagged project=agentic-ref (ADR-0050)."
  policy = templatefile("${path.module}/warehouse_policy.json.tftpl", {
    account_id = local.account_id
    region     = var.region
  })
}

resource "aws_iam_role_policy_attachment" "deploy_warehouse" {
  role       = aws_iam_role.deploy.name
  policy_arn = aws_iam_policy.deploy_warehouse.arn
}

# The release gate (ADR-0057, eval/release_gate.py) asks the product's two text models a few fixed questions
# before a promote. The rest of what it does is allowed above already, and a test checks it: the files in S3
# (releases/, recorded-replies/), Titan for a question to the documents, and dev's document index in S3 Vectors.
resource "aws_iam_policy" "deploy_release_gate" {
  name        = "aref-deploy-release-gate"
  description = "aref-deploy: ask the product's two text models, for the release gate (ADR-0057)."
  policy      = templatefile("${path.module}/release_gate_policy.json.tftpl", { region = var.region })
}

resource "aws_iam_role_policy_attachment" "deploy_release_gate" {
  role       = aws_iam_role.deploy.name
  policy_arn = aws_iam_policy.deploy_release_gate.arn
}
