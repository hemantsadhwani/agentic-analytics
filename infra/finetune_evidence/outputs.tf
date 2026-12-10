output "instance_id" { value = aws_instance.box.id }
output "results" { value = "s3://${local.bucket}/${local.run_prefix}/" }
output "watch" {
  value = "aws s3 cp s3://${local.bucket}/${local.run_prefix}/status.txt - --profile ${var.aws_profile}"
}
