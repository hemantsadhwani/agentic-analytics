// node --test infra/cloudfront/site_paths.test.mjs   (Node 18+, no packages)
// Runs the CloudFront Function's own file, unchanged, the way CloudFront calls it: handler(event).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const code = readFileSync(new URL("./site_paths.js", import.meta.url), "utf-8");
const handler = new Function(`${code}\nreturn handler;`)();

function viewerRequest(uri, querystring = {}) {
  return { version: "1.0", context: { eventType: "viewer-request" },
           viewer: { ip: "192.0.2.1" }, request: { method: "GET", uri, querystring, headers: {}, cookies: {} } };
}
const served = (uri, qs) => handler(viewerRequest(uri, qs)).uri;

test("app screens (no file extension) are served index.html", () => {
  for (const uri of ["/chat", "/reports", "/reports/", "/reports/monthly-business-review-20261208T101500Z-a1b2c3",
                     "/forecasts", "/ops", "/chat/", "/a/b/c", "/cases", "/cases/C-0123456789", "/approvals",
                     "/agents", "/quality", "/ask"]) {
    assert.equal(served(uri), "/index.html", uri);
  }
});

test("the root, real files and their paths are untouched", () => {
  for (const uri of ["/", "/index.html", "/privacy.html", "/config.json", "/report-frame.html",
                     "/favicon.svg", "/style.css", "/assets/index-B_VxwaLc.js", "/assets/index-CRXKPqln.css",
                     "/app.js", "/web.js", "/robots.txt"]) {
    assert.equal(served(uri), uri, uri);
  }
});

test("/api is never rewritten", () => {
  for (const uri of ["/api", "/api/", "/api/health", "/api/agui", "/api/me/agui", "/api/reports/x/decision"]) {
    assert.equal(served(uri), uri, uri);
  }
});

test("the query string is kept (/?q= and /chat?q= reach the app)", () => {
  const out = handler(viewerRequest("/chat", { q: { value: "sales in 2013" } }));
  assert.equal(out.uri, "/index.html");
  assert.deepEqual(out.querystring, { q: { value: "sales in 2013" } });
  assert.equal(served("/", { q: { value: "x" } }), "/");
});

test("it stays inside CloudFront Functions' limits and syntax", () => {
  assert.ok(Buffer.byteLength(code) < 10 * 1024, "function code must be under 10 KB");
  assert.doesNotMatch(code, /\b(require|import|export|async|await|fetch|setTimeout)\b/);
  assert.match(code, /^function handler\(event\) \{$/m);
});
