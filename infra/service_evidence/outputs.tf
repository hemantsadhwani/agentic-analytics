output "url" {
  description = "The service over HTTPS (CloudFront)."
  value       = "https://${aws_cloudfront_distribution.this.domain_name}"
}

output "alb_dns" {
  description = "The load balancer. Direct calls get 403: only CloudFront carries the secret header."
  value       = aws_lb.this.dns_name
}

output "build_bucket" { value = aws_s3_bucket.build.id }
output "codebuild_project" { value = aws_codebuild_project.image.name }
output "repository_url" { value = aws_ecr_repository.service.repository_url }
output "cluster" { value = aws_ecs_cluster.this.name }
output "log_group" { value = aws_cloudwatch_log_group.service.name }
