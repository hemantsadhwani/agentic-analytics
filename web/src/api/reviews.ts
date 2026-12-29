// Forecast reviews by the demand-planning agent (ADR-0036): the four calls the Investigate page
// makes, over the typed client. The types come from openapi.json (`npm run gen`); the service
// builds every field by code (agentic_reporting/core/demand_review/views.py). A body that does not
// have the envelope's shape is treated as an error, never drawn half.
import type { components } from "./schema";
import { api } from "./client";

export type ReviewView = components["schemas"]["ReviewView"];
export type VerdictView = components["schemas"]["VerdictView"];
export type ReviewState = ReviewView["state"];
export type Envelope = { available: boolean; review: ReviewView | null };
export type Outcome = { ok: true; envelope: Envelope } | { ok: false; message: string; code?: string };

const obj = (v: unknown): Record<string, unknown> | null => (typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Record<string, unknown>) : null);

/** The envelope, if the body has its shape: `available`, and a review with an id and a state. */
export function readEnvelope(v: unknown): Envelope | null {
  const o = obj(v);
  if (!o || typeof o.available !== "boolean") return null;
  if (o.review === null || o.review === undefined) return { available: o.available, review: null };
  const r = obj(o.review);
  if (!r || typeof r.id !== "string" || typeof r.state !== "string" || !obj(r.agent)) return null;
  return { available: o.available, review: r as unknown as ReviewView };
}

const UNREACHABLE = "The demand-planning agent could not be reached just now.";

function outcome(data: unknown, error: unknown, ok: boolean): Outcome {
  if (!ok) {
    const e = obj(error);
    const message = typeof e?.message === "string" && e.message ? e.message : UNREACHABLE;
    return { ok: false, message, code: typeof e?.error === "string" ? e.error : undefined };
  }
  const envelope = readEnvelope(data);
  return envelope ? { ok: true, envelope } : { ok: false, message: "The reply was not understood." };
}

async function guarded(call: () => Promise<Outcome>): Promise<Outcome> {
  try {
    return await call();
  } catch {
    return { ok: false, message: UNREACHABLE };
  }
}

/** The newest review of one series and month. Signed in: the /api/me/ variant, so the
 *  viewer's own flags (asked by you, can you sign) are filled in. */
export function lookupReview(seriesId: string, period: string, signedIn: boolean): Promise<Outcome> {
  return guarded(async () => {
    const query = { series_id: seriesId, period };
    const r = signedIn ? await api.GET("/api/me/reviews", { params: { query } }) : await api.GET("/api/reviews", { params: { query } });
    return outcome(r.data, r.error, r.response.ok);
  });
}

type OpenBody = components["schemas"]["ReviewOpenRequest"];

/** Ask for a review. `again`: ask the agent for a new one even when this month already has one
 *  (the service returns a running one as it is; a waiting one is replaced). The field has a
 *  server default (false), so the generated type marks it required; it is sent only when asked. */
export function askReview(seriesId: string, period: string, again = false): Promise<Outcome> {
  return guarded(async () => {
    const body = (again ? { series_id: seriesId, period, again: true } : { series_id: seriesId, period }) as OpenBody;
    const r = await api.POST("/api/me/reviews", { body });
    return outcome(r.data, r.error, r.response.ok);
  });
}

export function decideReview(id: string, decision: "approve" | "decline", comment: string): Promise<Outcome> {
  return guarded(async () => {
    const r = await api.POST("/api/me/reviews/{review}/decision", { params: { path: { review: id } }, body: { decision, comment } });
    return outcome(r.data, r.error, r.response.ok);
  });
}
