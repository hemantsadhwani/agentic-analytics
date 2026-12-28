# The agent on AgentCore Runtime. AgentCore checks the calling agent's token before the container starts;
# our door checks it again, and the person's token too.
resource "aws_iam_role" "agentcore" {
  name = "${local.name}-agentcore"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "bedrock-agentcore.amazonaws.com" },
      Condition = { StringEquals = { "aws:SourceAccount" = local.account_id },
    ArnLike = { "aws:SourceArn" = "arn:aws:bedrock-agentcore:${local.region}:${local.account_id}:*" } } }]
  })
}

resource "aws_iam_role_policy" "agentcore" {
  name = "least-privilege"
  role = aws_iam_role.agentcore.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(local.review_rights["agentcore"], [
      { Sid = "PullTheImage", Effect = "Allow", Action = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"], Resource = [aws_ecr_repository.agent.arn] },
      { Sid = "RegistrySignIn", Effect = "Allow", Action = ["ecr:GetAuthorizationToken"], Resource = ["*"] },
      { Sid    = "Logs", Effect = "Allow",
        Action = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"],
      Resource = ["arn:aws:logs:${local.region}:${local.account_id}:log-group:/aws/bedrock-agentcore/runtimes/*"] },
      { Sid = "FindLogGroups", Effect = "Allow", Action = ["logs:DescribeLogGroups"], Resource = ["*"] },
    ])
  })
}

resource "aws_bedrockagentcore_agent_runtime" "agent" {
  count                 = local.on
  agent_runtime_name    = replace(local.name, "-", "_")
  role_arn              = aws_iam_role.agentcore.arn
  platform_version      = "V2" # it gives idle memory back after two minutes; V1 bills it until the session ends
  environment_variables = merge(local.agent_env["agentcore"], { AWS_DEFAULT_REGION = local.region })

  agent_runtime_artifact {
    container_configuration { container_uri = local.image }
  }
  network_configuration { network_mode = "PUBLIC" }
  protocol_configuration { server_protocol = "A2A" }
  authorizer_configuration {
    custom_jwt_authorizer {
      discovery_url   = "${local.agent_env["agentcore"].AUTH_ISSUER}/.well-known/openid-configuration"
      allowed_clients = [aws_cognito_user_pool_client.agent.id]
    }
  }
  # Only listed headers reach the container. Without the second one no review could be asked for a person.
  request_header_configuration {
    request_header_allowlist = ["Authorization", "X-User-Authorization", "A2A-Version", "traceparent"]
  }
  lifecycle_configuration {
    idle_runtime_session_timeout = 60 # the shortest: a review that runs keeps the machine by /ping
    max_lifetime                 = 1800
  }
  depends_on = [aws_iam_role_policy.agentcore]
}

resource "aws_cloudwatch_log_group" "agentcore" {
  count             = local.on
  name              = "/aws/bedrock-agentcore/runtimes/${aws_bedrockagentcore_agent_runtime.agent[0].agent_runtime_id}-DEFAULT"
  retention_in_days = 7
}
