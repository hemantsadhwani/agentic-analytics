# Outputs of sign-in and the web gate (ADR-0025). Empty strings when auth_enabled = false.

output "user_pool_id" {
  value = local.auth_on ? aws_cognito_user_pool.users[0].id : ""
}

output "user_pool_client_id" {
  value = local.auth_client
}

output "sign_in_domain" {
  description = "The hosted sign-in page's address."
  value       = local.auth_page_url
}

output "sign_in_url" {
  description = "The hosted sign-in page for the web app client (the page adds PKCE itself)."
  value       = local.auth_on ? "${local.auth_page_url}/login?client_id=${local.auth_client}&response_type=code&scope=openid+email&redirect_uri=${urlencode(local.site_url)}" : ""
}

output "google_redirect_uri" {
  description = "Paste into the Google client's \"Authorized redirect URIs\" (ADR-0028). Known before Google is on."
  value       = local.auth_on ? "${local.auth_page_url}/oauth2/idpresponse" : ""
}

output "google_sign_in_url" {
  description = "A check: opens Google's account chooser, no Cognito form (identity_provider=Google). Sign in from the page (it adds PKCE). \"\" while Google is off."
  value       = local.google_on ? "${local.auth_page_url}/oauth2/authorize?identity_provider=Google&client_id=${local.auth_client}&response_type=code&scope=${join("+", local.auth_scopes)}&redirect_uri=${urlencode(local.site_url)}" : ""
}

output "state_table" {
  value = local.auth_on ? aws_dynamodb_table.state[0].name : ""
}

output "checkpoint_table" {
  value = local.auth_on ? aws_dynamodb_table.checkpoints[0].name : ""
}

output "report_function" {
  value = local.auth_on ? aws_lambda_function.report[0].function_name : ""
}

output "report_log_group" {
  value = local.auth_on ? aws_cloudwatch_log_group.report[0].name : ""
}
