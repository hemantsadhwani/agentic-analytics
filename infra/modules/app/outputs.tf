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
