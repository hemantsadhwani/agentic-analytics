# The image build parts became optional (var.pipeline_build_enabled, ADR-0026): prod builds
# nothing and runs the image dev built. These blocks tell Terraform that each existing dev
# resource is now item [0] of its list, so the live dev stack sees a move, never a
# destroy-and-create. Keep them: they cost nothing and protect any older state.

moved {
  from = aws_ecr_repository.pipeline
  to   = aws_ecr_repository.pipeline[0]
}

moved {
  from = aws_ecr_lifecycle_policy.pipeline
  to   = aws_ecr_lifecycle_policy.pipeline[0]
}

moved {
  from = aws_ecr_repository_policy.pipeline
  to   = aws_ecr_repository_policy.pipeline[0]
}

moved {
  from = aws_cloudwatch_log_group.codebuild
  to   = aws_cloudwatch_log_group.codebuild[0]
}

moved {
  from = aws_iam_role.codebuild
  to   = aws_iam_role.codebuild[0]
}

moved {
  from = aws_iam_role_policy.codebuild
  to   = aws_iam_role_policy.codebuild[0]
}

moved {
  from = aws_codebuild_project.pipeline_image
  to   = aws_codebuild_project.pipeline_image[0]
}
