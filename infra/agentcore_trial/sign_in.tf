# The trial's own user pool, with the same two kinds of token as dev: the calling agent's and the person's.
locals { token_url = "https://${aws_cognito_user_pool_domain.trial.domain}.auth.${local.region}.amazoncognito.com/oauth2/token" }

resource "aws_cognito_user_pool" "trial" {
  name           = local.name
  user_pool_tier = "LITE"
  admin_create_user_config { allow_admin_create_user_only = true } # nobody can sign up
}

resource "aws_cognito_user_pool_domain" "trial" {
  domain       = "${local.name}-${local.account_id}"
  user_pool_id = aws_cognito_user_pool.trial.id
}

resource "aws_cognito_resource_server" "agent" {
  user_pool_id = aws_cognito_user_pool.trial.id
  identifier   = local.name
  name         = "Demand agent (trial)"
  dynamic "scope" {
    for_each = ["review.request", "review.read", "review.sign"]
    content {
      scope_name        = scope.value
      scope_description = scope.value
    }
  }
}

resource "aws_cognito_user_pool_client" "agent" {
  name                                 = "${local.name}-caller"
  user_pool_id                         = aws_cognito_user_pool.trial.id
  generate_secret                      = true
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["client_credentials"]
  allowed_oauth_scopes                 = [for name in ["review.request", "review.read", "review.sign"] : "${local.name}/${name}"]
  explicit_auth_flows                  = ["ALLOW_REFRESH_TOKEN_AUTH"]
  depends_on                           = [aws_cognito_resource_server.agent]
}

# A password sign-in that only an AWS administrator can start: the test script signs its two people in with it.
resource "aws_cognito_user_pool_client" "person" {
  name                = "${local.name}-person"
  user_pool_id        = aws_cognito_user_pool.trial.id
  explicit_auth_flows = ["ALLOW_ADMIN_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"]
}

resource "aws_cognito_user_group" "planner" {
  name         = "demand-planner"
  user_pool_id = aws_cognito_user_pool.trial.id
}
