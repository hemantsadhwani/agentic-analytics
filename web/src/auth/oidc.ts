// Sign-in with Cognito's hosted page: authorization code + PKCE, through oidc-client-ts.
// Same behaviour as the old web.js (ADR-0025, ADR-0028):
//  * redirect_uri is the site ROOT (Cognito's settings do not change); after the code swap the
//    page goes to the path it started from (kept in the OIDC state, not in the URL);
//  * scope from config.json; "Continue with Google" adds identity_provider=Google;
//  * tokens in sessionStorage only (user AND the PKCE verifier/state), never localStorage;
//  * the refresh token is not kept: after the access token expires (60 s early), sign in again;
//  * sign-out drops the tokens and sends the browser to Cognito's /logout with logout_uri = root.
// No discovery call: Cognito's hosted-UI domain is not the issuer, so the endpoints are given.
import { UserManager, WebStorageStateStore, type User } from "oidc-client-ts";
import type { AuthConfig } from "@/config";

export const EARLY_S = 60;

export function home(origin = window.location.origin) {
  return origin + "/";
}

export function makeManager(cfg: AuthConfig, origin = window.location.origin): UserManager {
  const d = cfg.domain.replace(/\/+$/, "");
  return new UserManager({
    authority: d,
    metadata: {
      issuer: d,
      authorization_endpoint: `${d}/oauth2/authorize`,
      token_endpoint: `${d}/oauth2/token`,
      userinfo_endpoint: `${d}/oauth2/userInfo`,
      end_session_endpoint: `${d}/logout`,
    },
    client_id: cfg.client_id,
    redirect_uri: home(origin),
    post_logout_redirect_uri: home(origin),
    response_type: "code",
    scope: cfg.scope,
    userStore: new WebStorageStateStore({ store: window.sessionStorage, prefix: "aref.auth." }),
    stateStore: new WebStorageStateStore({ store: window.sessionStorage, prefix: "aref.pkce." }),
    automaticSilentRenew: false,
    monitorSession: false,
    loadUserInfo: false,
    revokeTokensOnSignout: false,
  });
}

export type ReturnState = { returnTo?: string };

export function isCallback(search = window.location.search) {
  const q = new URLSearchParams(search);
  return q.has("code") && q.has("state");
}

/** Swap the one-time code for tokens. The code is dropped from the address at once. */
export async function finishSignIn(mgr: UserManager): Promise<{ user: User | null; returnTo: string }> {
  const url = window.location.href;
  window.history.replaceState(null, "", "/");
  try {
    const user = await mgr.signinRedirectCallback(url);
    if (user.refresh_token) {
      user.refresh_token = undefined; // not kept at all, as before
      await mgr.storeUser(user);
    }
    const st = (user.state ?? {}) as ReturnState;
    return { user, returnTo: typeof st.returnTo === "string" && st.returnTo.startsWith("/") ? st.returnTo : "/" };
  } catch {
    return { user: null, returnTo: "/" }; // a wrong or stale state: stay signed out, as before
  }
}

export function signInRedirect(mgr: UserManager, provider?: "Google", returnTo = "/") {
  return mgr.signinRedirect({
    state: { returnTo } satisfies ReturnState,
    extraQueryParams: provider ? { identity_provider: provider } : undefined,
  });
}

export async function signOutRedirect(mgr: UserManager, cfg: AuthConfig) {
  await mgr.removeUser();
  await mgr.clearStaleState();
  const q = new URLSearchParams({ client_id: cfg.client_id, logout_uri: home() });
  window.location.assign(`${cfg.domain.replace(/\/+$/, "")}/logout?${q.toString()}`);
}

export function isLive(user: User | null): user is User {
  return !!user && !!user.access_token && !!user.expires_at && Date.now() < (user.expires_at - EARLY_S) * 1000;
}

/** Claims for DISPLAY only (name, approver badge). The service verifies the token itself. */
export function claims(jwt: string): Record<string, unknown> {
  try {
    const part = jwt.split(".")[1] ?? "";
    const b64 = part.replace(/-/g, "+").replace(/_/g, "/");
    const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    return JSON.parse(new TextDecoder().decode(bytes)) as Record<string, unknown>;
  } catch {
    return {};
  }
}

export function displayName(accessToken: string): string {
  const u = String(claims(accessToken).username ?? "");
  return /^google_/i.test(u) ? "a Google user" : u || "you";
}

export function isApproverToken(accessToken: string): boolean {
  const g = claims(accessToken)["cognito:groups"];
  return Array.isArray(g) && g.includes("approver");
}
