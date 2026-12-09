# One HTTPS address for the page and the API, so the browser never makes a cross-origin call.
#
#   behaviour             origin                          headers policy           function
#   /api/agui             agui (function URL, streaming)  managed security         -
#   /api/me/agui          agui (function URL, streaming)  managed security         -
#   /api/*                api (API Gateway)               managed security         -
#   /report-frame.html    site (S3)                       report viewer (own CSP)  -
#   default (/*)          site (S3)                       site (strict CSP)        site paths
#
# CloudFront takes the first ordered behaviour that matches, in this order, so the two AG-UI
# paths must come before /api/*. The agui pair exists only with the service image and once the
# deploy has passed the function URL's host in (var.agui_origin_host, agui.tf).
data "aws_cloudfront_cache_policy" "optimized" { name = "Managed-CachingOptimized" }
data "aws_cloudfront_cache_policy" "disabled" { name = "Managed-CachingDisabled" }
data "aws_cloudfront_origin_request_policy" "all_but_host" { name = "Managed-AllViewerExceptHostHeader" }
data "aws_cloudfront_response_headers_policy" "security" { name = "Managed-SecurityHeadersPolicy" }

resource "aws_cloudfront_origin_access_control" "site" {
  name                              = "${local.name}-site"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

# --- the page's security headers (ADR-0031) ----------------------------------------------------
# The policy text lives in ONE file, web/csp.json, which the web build's tests also read
# (web/scripts/csp.test.ts). CloudFront adds one origin to connect-src: Cognito's sign-in domain,
# because the page posts the sign-in code exchange there (/oauth2/token). Sign-in, sign-out and
# Google are navigations, which connect-src does not govern.
locals {
  csp            = jsondecode(file("${path.module}/../../../web/csp.json"))
  csp_connect_to = local.auth_on ? [local.auth_page_url] : []
  site_csp = join("; ", [for d in local.csp.app :
  startswith(d, "connect-src ") ? join(" ", concat([d], local.csp_connect_to)) : d])
  viewer_csp  = join("; ", local.csp.viewer)
  viewer_path = local.csp.viewer_path
}

# Everything Managed-SecurityHeadersPolicy sends (the values it had on 8 Dec 2026, read from
# CloudFront: HSTS one year, nosniff, SAMEORIGIN, strict-origin-when-cross-origin, XSS block),
# plus the strict Content-Security-Policy. The CSP's frame-ancestors 'none' is the rule modern
# browsers follow; X-Frame-Options stays as it was for older ones.
resource "aws_cloudfront_response_headers_policy" "site" {
  name    = "${local.name}-site"
  comment = "The page: security headers plus the strict CSP (web/csp.json)"
  security_headers_config {
    content_security_policy {
      content_security_policy = local.site_csp
      override                = true
    }
    content_type_options { override = true }
    frame_options {
      frame_option = "SAMEORIGIN"
      override     = false
    }
    referrer_policy {
      referrer_policy = "strict-origin-when-cross-origin"
      override        = false
    }
    strict_transport_security {
      access_control_max_age_sec = 31536000
      override                   = false
    }
    xss_protection {
      protection = true
      mode_block = true
      override   = false
    }
  }
}

# The report viewer (/report-frame.html): a report page is one self-contained document with an
# inline <style> and an inline <script> (render_html.py), so its policy allows inline code, and
# only there. "sandbox allow-scripts" makes it an opaque origin even when opened on its own; the
# app frames it by URL with sandbox="allow-scripts" and hands it the report with postMessage.
# SAMEORIGIN: only the site itself may frame it.
resource "aws_cloudfront_response_headers_policy" "report_viewer" {
  name    = "${local.name}-report-viewer"
  comment = "The report viewer: its own sandboxed CSP (web/csp.json viewer)"
  security_headers_config {
    content_security_policy {
      content_security_policy = local.viewer_csp
      override                = true
    }
    content_type_options { override = true }
    frame_options {
      frame_option = "SAMEORIGIN"
      override     = true
    }
    referrer_policy {
      referrer_policy = "no-referrer"
      override        = true
    }
    strict_transport_security {
      access_control_max_age_sec = 31536000
      override                   = false
    }
    xss_protection {
      protection = true
      mode_block = true
      override   = false
    }
  }
}

# --- the app's screens are paths, not files (ADR-0031) -----------------------------------------
# A viewer-request function on the site behaviour only: /chat, /reports, /reports/<id> are served
# /index.html; /, real files and /api/* are untouched. Not a distribution-wide error page, which
# would also turn API errors into the page. Code and tests: infra/cloudfront/.
resource "aws_cloudfront_function" "site_paths" {
  name    = "${local.name}-site-paths"
  runtime = "cloudfront-js-2.0"
  comment = "Single-page app: a path without a file extension is served /index.html"
  publish = true
  code    = file("${path.module}/../../cloudfront/site_paths.js")
}

resource "aws_cloudfront_distribution" "site" {
  enabled             = true
  comment             = "${local.name}: site and API"
  default_root_object = "index.html"
  price_class         = "PriceClass_200" # includes India
  http_version        = "http2and3"

  origin {
    origin_id                = "site"
    domain_name              = aws_s3_bucket.site.bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.site.id
  }

  origin {
    origin_id   = "api"
    domain_name = replace(aws_apigatewayv2_api.api.api_endpoint, "https://", "")
    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "https-only"
      origin_ssl_protocols   = ["TLSv1.2"]
      origin_read_timeout    = 30 # API Gateway's own limit is 30 s
    }
    custom_header {
      name  = "x-origin-verify"
      value = random_password.origin.result
    }
  }

  # The streaming function's URL (agui.tf). Read timeout: the longest CloudFront waits for the
  # first byte and between two chunks. The service sends RUN_STARTED at once and a keep-alive
  # comment every 5 s, so 60 s (the most without a quota increase) leaves room for a cold start
  # (image pull, uvicorn start) before the first byte. There is no limit on the whole response.
  dynamic "origin" {
    for_each = local.agui_routed ? ["agui"] : []
    content {
      origin_id   = origin.value
      domain_name = var.agui_origin_host # this stack's own output agui_url_host (agui.tf)
      custom_origin_config {
        http_port                = 80
        https_port               = 443
        origin_protocol_policy   = "https-only"
        origin_ssl_protocols     = ["TLSv1.2"]
        origin_read_timeout      = 60
        origin_keepalive_timeout = 60
      }
      custom_header {
        name  = "x-origin-verify" # the same secret: the service refuses /api/ calls without it
        value = random_password.origin.result
      }
    }
  }

  default_cache_behavior {
    target_origin_id           = "site"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.optimized.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.site.id
    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.site_paths.arn
    }
  }

  # Before /api/*: the first match wins. Caching off, every viewer header but Host forwarded
  # (Authorization for /api/me/agui; a function URL needs its own Host), not compressed (so
  # nothing waits to fill a compression buffer), the API's own headers policy.
  dynamic "ordered_cache_behavior" {
    for_each = local.agui_paths
    content {
      path_pattern               = ordered_cache_behavior.value
      target_origin_id           = "agui"
      viewer_protocol_policy     = "https-only"
      allowed_methods            = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
      cached_methods             = ["GET", "HEAD"]
      compress                   = false
      cache_policy_id            = data.aws_cloudfront_cache_policy.disabled.id
      origin_request_policy_id   = data.aws_cloudfront_origin_request_policy.all_but_host.id
      response_headers_policy_id = data.aws_cloudfront_response_headers_policy.security.id
    }
  }

  ordered_cache_behavior {
    path_pattern               = "/api/*"
    target_origin_id           = "api"
    viewer_protocol_policy     = "https-only"
    allowed_methods            = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.disabled.id
    origin_request_policy_id   = data.aws_cloudfront_origin_request_policy.all_but_host.id
    response_headers_policy_id = data.aws_cloudfront_response_headers_policy.security.id
  }

  ordered_cache_behavior {
    path_pattern               = local.viewer_path
    target_origin_id           = "site"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.optimized.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.report_viewer.id
  }

  restrictions {
    geo_restriction { restriction_type = "none" }
  }

  viewer_certificate { cloudfront_default_certificate = true }
}
