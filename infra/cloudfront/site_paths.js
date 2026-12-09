// CloudFront Function, viewer request, on the SITE behaviour only (ADR-0031). Runtime
// cloudfront-js-2.0. The app is a single-page app: its screens (/chat, /reports, /reports/<id>)
// are not files, so a path whose last part has no "." is served /index.html and the app's
// router draws the screen. "/" is left alone (the distribution's default root object is
// index.html); a real file (/privacy.html, /config.json, /assets/x.js) is left alone, and a
// missing one stays a miss. /api/* is a separate behaviour and never reaches this function; the
// check below only makes that certain if someone attaches it there by mistake.
// Tested by infra/cloudfront/site_paths.test.mjs (node --test), which runs THIS file unchanged.
function handler(event) {
  var request = event.request;
  var uri = request.uri;
  if (uri === "/" || uri === "/api" || uri.indexOf("/api/") === 0) {
    return request;
  }
  var last = uri.substring(uri.lastIndexOf("/") + 1);
  if (last.indexOf(".") === -1) {
    request.uri = "/index.html";
  }
  return request;
}
