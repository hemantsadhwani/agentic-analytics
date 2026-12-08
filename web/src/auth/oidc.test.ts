import { OidcClient } from "oidc-client-ts";
import { beforeEach, describe, expect, it } from "vitest";
import { claims, displayName, isApproverToken, isLive, makeManager } from "./oidc";

const cfg = { domain: "https://aref-dev-x.auth.ap-south-1.amazoncognito.com", client_id: "abc123", scope: "openid email profile", google: true };
const jwt = (payload: object) => `h.${btoa(JSON.stringify(payload)).replace(/=+$/, "").replace(/\+/g, "-").replace(/\//g, "_")}.s`;

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
});

describe("sign-in settings (same as web.js)", () => {
  it("code + PKCE to the site root with the configured scope; state and verifier in sessionStorage only", async () => {
    const mgr = makeManager(cfg, "https://d1u48d0s5pms0q.cloudfront.net");
    const client = new OidcClient(mgr.settings);
    const req = await client.createSigninRequest({ state: { returnTo: "/reports" }, extraQueryParams: { identity_provider: "Google" } });
    const u = new URL(req.url);
    expect(u.origin + u.pathname).toBe(`${cfg.domain}/oauth2/authorize`);
    expect(u.searchParams.get("response_type")).toBe("code");
    expect(u.searchParams.get("client_id")).toBe("abc123");
    expect(u.searchParams.get("redirect_uri")).toBe("https://d1u48d0s5pms0q.cloudfront.net/");
    expect(u.searchParams.get("scope")).toBe("openid email profile");
    expect(u.searchParams.get("code_challenge_method")).toBe("S256");
    expect(u.searchParams.get("code_challenge")).toBeTruthy();
    expect(u.searchParams.get("identity_provider")).toBe("Google");
    expect(Object.keys(sessionStorage).some((k) => k.startsWith("aref.pkce."))).toBe(true);
    expect(localStorage.length).toBe(0);
  });

  it("token endpoint and logout are Cognito's", () => {
    const mgr = makeManager(cfg);
    expect(mgr.settings.metadata?.token_endpoint).toBe(`${cfg.domain}/oauth2/token`);
    expect(mgr.settings.metadata?.end_session_endpoint).toBe(`${cfg.domain}/logout`);
    expect(mgr.settings.automaticSilentRenew).toBe(false);
  });
});

describe("display-only claims", () => {
  it("name and approver badge from the access token", () => {
    expect(displayName(jwt({ username: "hemant" }))).toBe("hemant");
    expect(displayName(jwt({ username: "google_1234" }))).toBe("a Google user");
    expect(isApproverToken(jwt({ "cognito:groups": ["approver"] }))).toBe(true);
    expect(isApproverToken(jwt({}))).toBe(false);
    expect(claims("garbage")).toEqual({});
  });

  it("a token is live until 60 s before it expires", () => {
    const now = Math.floor(Date.now() / 1000);
    expect(isLive({ access_token: "a", expires_at: now + 120 } as never)).toBe(true);
    expect(isLive({ access_token: "a", expires_at: now + 30 } as never)).toBe(false);
    expect(isLive(null)).toBe(false);
  });
});
