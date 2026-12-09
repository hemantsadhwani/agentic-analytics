// The CSP the browser tests run under (vite.config.ts) must be the one CloudFront sends
// (web/csp.json, read by infra/modules/app/cdn.tf). CloudFront adds exactly one thing: the
// Cognito sign-in origin in connect-src, because the page posts the code exchange there.
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { CSP, VIEWER_CSP, VIEWER_PATH } from "../vite.config";

const web = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const policy = JSON.parse(readFileSync(path.join(web, "csp.json"), "utf-8")) as {
  app: string[];
  viewer: string[];
  viewer_path: string;
};

describe("one CSP for the tests and the site", () => {
  it("the app policy in vite.config.ts is web/csp.json's", () => {
    expect(CSP).toBe(policy.app.join("; "));
  });

  it("the report viewer's policy and path are web/csp.json's", () => {
    expect(VIEWER_CSP).toBe(policy.viewer.join("; "));
    expect(VIEWER_PATH).toBe(policy.viewer_path);
  });

  it("keeps the rules ADR-0031 names", () => {
    for (const d of ["script-src 'self'", "object-src 'none'", "base-uri 'self'", "frame-ancestors 'none'"]) {
      expect(policy.app).toContain(d);
    }
    expect(policy.app.join(";")).not.toMatch(/unsafe-inline|unsafe-eval/);
    expect(policy.viewer[0]).toBe("sandbox allow-scripts"); // an opaque origin, even opened on its own
    expect(policy.viewer.join(";")).not.toMatch(/allow-same-origin/);
  });
});
