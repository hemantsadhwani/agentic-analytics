output "state_bucket" {
  description = "terraform init -backend-config=bucket=<this>; GitHub variable TF_STATE_BUCKET."
  value       = aws_s3_bucket.state.bucket
}

output "deploy_role_arn" {
  description = "GitHub variable AWS_DEPLOY_ROLE_ARN."
  value       = aws_iam_role.deploy.arn
}

output "oidc_provider_arn" {
  value = local.oidc_provider_arn
}

output "workload_boundary_arn" {
  value = aws_iam_policy.workload_boundary.arn
}

output "trusted_subjects" {
  description = "The only OIDC subjects that may take the deploy role on."
  value       = local.github_subjects
}
