output "ecr_repository_url" { value = module.app.ecr_repository_url }
output "codebuild_project" { value = module.app.codebuild_project }
output "pipeline_function" { value = module.app.pipeline_function }
output "pipeline_log_group" { value = module.app.pipeline_log_group }
output "codebuild_log_group" { value = module.app.codebuild_log_group }
output "alarm_topic" { value = module.app.alarm_topic }
output "mcp_url" { value = module.app.mcp_url }
output "pipeline_image" { value = module.app.pipeline_image }
