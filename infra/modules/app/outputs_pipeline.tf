output "ecr_repository_url" {
  value = local.pipeline_build ? aws_ecr_repository.pipeline[0].repository_url : ""
}

output "codebuild_project" {
  value = local.pipeline_build ? aws_codebuild_project.pipeline_image[0].name : ""
}

output "pipeline_function" {
  description = "\"\" until pipeline_image_tag is set."
  value       = local.pipeline_on ? aws_lambda_function.pipeline[0].function_name : ""
}

output "pipeline_log_group" {
  value = aws_cloudwatch_log_group.pipeline.name
}

output "codebuild_log_group" {
  value = local.pipeline_build ? aws_cloudwatch_log_group.codebuild[0].name : ""
}

output "alarm_topic" {
  value = aws_sns_topic.alarms.arn
}

output "mcp_url" {
  description = "\"\" unless mcp_lambda_enabled."
  value       = local.mcp_on ? "${aws_lambda_function_url.mcp[0].function_url}mcp" : ""
}

output "pipeline_image" {
  description = "The image the pipeline Lambda runs (tag in dev, digest in prod). \"\" until it exists."
  value       = local.pipeline_on ? local.pipeline_image : ""
}
