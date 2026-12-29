output "site_url" {
  description = "The page and the API, one HTTPS address."
  value       = "https://${aws_cloudfront_distribution.site.domain_name}"
}

output "api_endpoint" {
  description = "Direct API Gateway URL: it refuses requests without CloudFront's secret header."
  value       = aws_apigatewayv2_api.api.api_endpoint
}

output "artifacts_bucket" {
  value = aws_s3_bucket.artifacts.id
}

output "forecast_store_uri" {
  description = "Where the chat Lambda reads the forecast store."
  value       = "s3://${aws_s3_bucket.artifacts.id}/${local.forecast_key}"
}

output "chat_function" {
  value = aws_lambda_function.chat.function_name
}

output "chat_log_group" {
  value = aws_cloudwatch_log_group.chat.name
}

output "budget_table" {
  value = aws_dynamodb_table.budget.name
}

output "distribution_id" {
  description = "The CloudFront distribution: the deploy clears its cache after a new page."
  value       = aws_cloudfront_distribution.site.id
}

output "site_bucket" {
  description = "The page's bucket: deploy.yml and promote.yml upload the web build here (infra/site_upload.py)."
  value       = aws_s3_bucket.site.id
}

output "agui_function" {
  description = "The streaming function behind /api/agui and /api/me/agui (ADR-0031). \"\" until the service image exists."
  value       = local.agui_on ? aws_lambda_function.agui[0].function_name : ""
}

output "agui_url_host" {
  description = "The streaming function URL's host. The deploy passes it back as agui_origin_host (agui.tf). Not secret: without CloudFront's header the service answers 403."
  value       = local.agui_url_host
}
