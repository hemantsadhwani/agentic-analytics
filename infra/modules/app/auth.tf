# Sign-in (ADR-0025): a Cognito user pool with its hosted sign-in page, and a JWT authorizer
# on the HTTP API. An admin creates every test user (no self sign-up with a password). Off when
# auth_enabled = false. "Continue with Google" (ADR-0028) is on when both google_* are set.
#
#   page --(redirect, code + PKCE)--> Cognito hosted sign-in --(code)--> page
#   page --(code + verifier)--> Cognito /oauth2/token --> access token (60 min)
#   page --(Authorization: Bearer <access token>)--> CloudFront --> API Gateway: the JWT
#   authorizer checks signature, issuer, audience (the app client) and expiry --> Lambda

locals {
  auth_on   = var.auth_enabled
  google_on = local.auth_on && var.google_client_id != ""                # the secret must come with it (validation)
  site_url  = "https://${aws_cloudfront_distribution.site.domain_name}/" # sign-in returns here
  # Google sign-in adds the "profile" scope (the first name, names.py). Off: exactly as before.
  auth_scopes = local.google_on ? ["openid", "email", "profile"] : ["openid", "email"]
}

resource "aws_cognito_user_pool" "users" {
  count = local.auth_on ? 1 : 0
  name  = "${local.name}-users"
  # Lite: sign-in, groups, the classic hosted page and TOTP MFA. 10,000 active users a
  # month are free on Lite and Essentials (cognito pricing page, checked 5 Dec 2026).
  user_pool_tier      = "LITE"
  deletion_protection = var.force_destroy ? "INACTIVE" : "ACTIVE" # dev must be destroyable
  # Sign in with the user name or the e-mail address. The user name (e.g. "asha") is what
  # the page shows; the code never uses it as the id (the id is the token's sub).
  alias_attributes         = ["email"]
  auto_verified_attributes = ["email"]
  mfa_configuration        = "OPTIONAL"

  software_token_mfa_configuration { enabled = true } # authenticator apps; no SMS cost

  username_configuration { case_sensitive = false }

  # No self sign-up with a password. Google users are still created at their first sign-in:
  # "If you do not enable self-registration, new users must be created by administrative API
  # actions using IAM API credentials or by sign-in with federated providers."
  # (docs.aws.amazon.com/cognito/latest/developerguide/how-to-create-user-accounts.html, ADR-0028)
  admin_create_user_config { allow_admin_create_user_only = true }

  password_policy {
    minimum_length                   = 12
    require_lowercase                = true
    require_uppercase                = true
    require_numbers                  = true
    require_symbols                  = true
    temporary_password_validity_days = 3 # the first password must be changed within 3 days
  }

  account_recovery_setting {
    recovery_mechanism {
      name     = "verified_email"
      priority = 1
    }
  }
}

# The page's app client: a public client (no secret, because a browser cannot keep one),
# authorization code flow; the page adds PKCE. Tokens last 60 minutes, then sign in again.
resource "aws_cognito_user_pool_client" "web" {
  count                                = local.auth_on ? 1 : 0
  name                                 = "${local.name}-web"
  user_pool_id                         = aws_cognito_user_pool.users[0].id
  generate_secret                      = false
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = local.auth_scopes
  supported_identity_providers         = local.google_on ? ["COGNITO", "Google"] : ["COGNITO"]
  callback_urls                        = [local.site_url]
  logout_urls                          = [local.site_url]
  explicit_auth_flows                  = ["ALLOW_USER_SRP_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"]
  prevent_user_existence_errors        = "ENABLED"
  enable_token_revocation              = true
  access_token_validity                = 60
  id_token_validity                    = 60
  refresh_token_validity               = 12

  token_validity_units {
    access_token  = "minutes"
    id_token      = "minutes"
    refresh_token = "hours"
  }

  depends_on = [aws_cognito_identity_provider.google] # the client may name "Google" only once it exists
}

# "Continue with Google" (ADR-0028). Anyone with a Google account may sign in; they get no
# role (roles come only from groups an admin sets). Type "Google" is a social provider: free up
# to 10,000 monthly active users on Lite, like a password user (aws.amazon.com/cognito/pricing).
# Google sends the person back to https://<sign-in domain>/oauth2/idpresponse (output
# google_redirect_uri), which must be listed in the Google client. Cognito makes the user at
# the first sign-in, named "google_<Google's id>" (lower case: the pool is case-insensitive).
resource "aws_cognito_identity_provider" "google" {
  count         = local.google_on ? 1 : 0
  user_pool_id  = aws_cognito_user_pool.users[0].id
  provider_name = "Google"
  provider_type = "Google"
  provider_details = {
    client_id        = var.google_client_id
    client_secret    = var.google_client_secret # sensitive: kept in the encrypted S3 state only
    authorize_scopes = "openid email profile"
  }
  # email: so an admin can find the person to make them an approver (runbook step 47).
  # email_verified is NOT mapped on purpose: e-mail is a sign-in alias here, and a verified
  # copy of a test user's address would move that alias to the Google user ("Only the last
  # user who has verified the attribute can sign in with it", user-pool-settings-attributes).
  attribute_mapping = {
    email      = "email"
    given_name = "given_name"
    name       = "name"
    username   = "sub"
  }
  lifecycle {
    # Cognito fills in Google's own addresses; without this every plan would show them as a
    # change. Not seen on AWS yet (ADR-0028, "not checked yet").
    ignore_changes = [
      provider_details["attributes_url"], provider_details["attributes_url_add_attributes"],
      provider_details["authorize_url"], provider_details["oidc_issuer"],
      provider_details["token_request_method"], provider_details["token_url"],
    ]
  }
}

resource "random_string" "auth_domain" {
  count   = local.auth_on ? 1 : 0
  length  = 6
  upper   = false
  special = false
}

# https://aref-dev-<random>.auth.ap-south-1.amazoncognito.com: the hosted sign-in page.
# Version 1 = the classic hosted page. Version 2 ("managed login") needs the Essentials plan
# and a style resource per app client, which the pinned provider (5.x) does not have.
resource "aws_cognito_user_pool_domain" "web" {
  count                 = local.auth_on ? 1 : 0
  domain                = "${local.name}-${random_string.auth_domain[0].result}"
  user_pool_id          = aws_cognito_user_pool.users[0].id
  managed_login_version = 1
}

# Members of this group get the "approver" role (identity.user_from_claims).
resource "aws_cognito_user_group" "approver" {
  count        = local.auth_on ? 1 : 0
  name         = "approver"
  user_pool_id = aws_cognito_user_pool.users[0].id
  description  = "May publish or reject a report at the gate."
}

# Members may find the documents uploaded under incoming/finance/ (specs/documents.yaml). The group
# gives no role. To add a person: docs/runbooks/ingestion.md, section 3.
resource "aws_cognito_user_group" "finance" {
  count        = local.auth_on ? 1 : 0
  name         = "finance"
  user_pool_id = aws_cognito_user_pool.users[0].id
  description  = "May read the documents in the finance folder. Gives no role."
}

resource "aws_apigatewayv2_authorizer" "jwt" {
  count            = local.auth_on ? 1 : 0
  api_id           = aws_apigatewayv2_api.api.id
  name             = "${local.name}-cognito"
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]
  jwt_configuration {
    # An access token has no "aud"; API Gateway then checks its "client_id" against this.
    audience = [aws_cognito_user_pool_client.web[0].id]
    issuer   = "https://${aws_cognito_user_pool.users[0].endpoint}"
  }
}

locals {
  auth_issuer   = local.auth_on ? "https://${aws_cognito_user_pool.users[0].endpoint}" : ""
  auth_client   = local.auth_on ? aws_cognito_user_pool_client.web[0].id : ""
  auth_page_url = local.auth_on ? "https://${aws_cognito_user_pool_domain.web[0].domain}.auth.${local.region}.amazoncognito.com" : ""
}
