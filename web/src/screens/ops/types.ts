// The two bodies the Operations page reads: GET /api/ops and GET /api/ops/trace/{key}
// (agentic_reporting/core/ops.py). openapi.json declares the routes but not these 200 bodies, so
// they are typed here by hand; when the service declares response models, `npm run gen` types
// them and these can go. Read field by field (as src/api/views.ts does), never cast: a body
// without the right shape is an error.
import type { Trace, TraceSpan } from "@/blocks/model";

/** The model calls that one agent made with one prompt, in one answer. */
export type PromptCalls = { agent: string; prompt: string; hash: string };

export type OpsRow = {
  key: string;
  at: string;
  route: string;
  status: string;
  seconds: number;
  cost_usd: number;
  error: boolean;
  spans: number;
  model_calls: number;
  calls_by_prompt: PromptCalls[];
};

export type OpsTotals = {
  answers: number;
  errors: number;
  p50_s: number | null;
  p95_s: number | null;
  cost_usd: number;
  model_calls: number;
};

export type OpsRoute = { route: string; answers: number; p50_s: number | null; cost_usd: number };

export type OpsView = {
  available: boolean;
  reason: string;
  window_hours: number;
  updated_at: string;
  totals: OpsTotals;
  by_route: OpsRoute[];
  slowest: OpsRow[];
  recent: OpsRow[];
};

export type OpsTrace = { key: string; at: string; route: string; status: string; seconds: number; cost_usd: number; trace: Trace };

type O = Record<string, unknown>;
const obj = (v: unknown): O | null => (typeof v === "object" && v !== null && !Array.isArray(v) ? (v as O) : null);
const list = (v: unknown): O[] => (Array.isArray(v) ? v.map(obj).filter((x): x is O => x !== null) : []);
const s = (v: unknown): string => (typeof v === "string" ? v : "");
const n = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const n0 = (v: unknown): number => n(v) ?? 0;

const readCalls = (v: unknown): PromptCalls[] =>
  list(v).map((c) => ({ agent: s(c.agent), prompt: s(c.prompt), hash: s(c.hash) })).filter((c) => c.agent);

function readRow(r: O): OpsRow {
  return {
    key: s(r.key),
    at: s(r.at),
    route: s(r.route),
    status: s(r.status),
    seconds: n0(r.seconds),
    cost_usd: n0(r.cost_usd),
    error: r.error === true,
    spans: n0(r.spans),
    model_calls: n0(r.model_calls),
    calls_by_prompt: readCalls(r.calls_by_prompt),
  };
}

/** The /api/ops body, or null when it does not have the envelope's shape. */
export function readOps(v: unknown): OpsView | null {
  const o = obj(v);
  if (!o || typeof o.available !== "boolean") return null;
  const t = obj(o.totals) ?? {};
  return {
    available: o.available,
    reason: s(o.reason),
    window_hours: n(o.window_hours) ?? 24,
    updated_at: s(o.updated_at),
    totals: {
      answers: n0(t.answers),
      errors: n0(t.errors),
      p50_s: n(t.p50_s),
      p95_s: n(t.p95_s),
      cost_usd: n0(t.cost_usd),
      model_calls: n0(t.model_calls),
    },
    by_route: list(o.by_route).map((r) => ({ route: s(r.route), answers: n0(r.answers), p50_s: n(r.p50_s), cost_usd: n0(r.cost_usd) })),
    slowest: list(o.slowest).map(readRow).filter((r) => r.key),
    recent: list(o.recent).map(readRow).filter((r) => r.key),
  };
}

const KINDS = new Set<TraceSpan["kind"]>(["agent", "tool", "model", "guardrail", "step"]);

function isSpan(v: unknown): v is TraceSpan {
  const sp = obj(v);
  return (
    !!sp &&
    typeof sp.name === "string" &&
    KINDS.has(sp.kind as TraceSpan["kind"]) &&
    n(sp.depth) !== null &&
    n(sp.start_ms) !== null &&
    n(sp.ms) !== null
  );
}

/** A trace block, if the value has its shape (every span checked). */
export function readTrace(v: unknown): Trace | null {
  const t = obj(v);
  if (!t || t.type !== "trace" || typeof t.trace_id !== "string" || n(t.total_ms) === null) return null;
  const spans = Array.isArray(t.spans) ? t.spans : [];
  if (!spans.every(isSpan)) return null;
  return t as unknown as Trace;
}

/** The /api/ops/trace/{key} body, or null. */
export function readOpsTrace(v: unknown): OpsTrace | null {
  const o = obj(v);
  const trace = readTrace(o?.trace);
  if (!o || !trace) return null;
  return { key: s(o.key), at: s(o.at), route: s(o.route), status: s(o.status), seconds: n0(o.seconds), cost_usd: n0(o.cost_usd), trace };
}
