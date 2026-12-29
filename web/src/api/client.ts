// The REST client, typed from openapi.json (`npm run gen`). One middleware adds the token to
// the signed-in routes and turns a 401 into "please sign in again", as web.js did.
import createClient, { type Middleware } from "openapi-fetch";
import type { paths } from "./schema";
import { visitorSession } from "./visitor";

type Session = {
  token: () => string | null; // null: not signed in, or expired
  onExpired: (message: string) => void;
};

let session: Session = { token: () => null, onExpired: () => {} };
export function setSession(s: Session) {
  session = s;
}
export function currentToken() {
  return session.token();
}
export function expireSession(message: string) {
  session.onExpired(message);
}

export const SIGNED_IN = /^\/api\/(me\/|reports)/;
/** Routes a visitor may call too: they carry the token when there is one, else this browser's session. */
export const OPEN_TO_ALL = /^\/api\/(tower\/|agents$|quality$|feedback$)/;

export class NotSignedInError extends Error {}

const auth: Middleware = {
  onRequest({ request, schemaPath }) {
    const t = session.token();
    if (OPEN_TO_ALL.test(schemaPath)) {
      if (t) request.headers.set("authorization", `Bearer ${t}`);
      else request.headers.set("x-visitor-session", visitorSession());
      return request;
    }
    if (!SIGNED_IN.test(schemaPath)) return request;
    if (!t) {
      session.onExpired("Your sign-in has expired. Please sign in again.");
      throw new NotSignedInError("not signed in");
    }
    request.headers.set("authorization", `Bearer ${t}`);
    return request;
  },
  onResponse({ response, schemaPath }) {
    const checked = SIGNED_IN.test(schemaPath) || OPEN_TO_ALL.test(schemaPath);
    if (response.status === 401 && checked) session.onExpired("Please sign in again.");
    return response;
  },
};

export function makeClient(baseUrl = typeof window === "undefined" ? "http://localhost" : window.location.origin, fetchImpl?: typeof fetch) {
  // fetch is looked up on each call (not captured at start), so tests can replace it
  const c = createClient<paths>({ baseUrl, fetch: fetchImpl ?? ((r: Request) => globalThis.fetch(r)) });
  c.use(auth);
  return c;
}

export const api = makeClient();
