// One investigation's trace (ADR-0037) as the service sends it under the answer, written by
// hand in the shape of blocks.py `Trace`: a planner, then three agents at the same time
// (overlapping start_ms), each with tool and model children, one failed tool, the checker and
// the writer. Numbers and names only, as the service sends them. Also the two /api/ops bodies
// the Operations page reads. No relative-path aliases: Playwright imports this.
import type { Trace } from "../blocks/model";

const MODEL = "deepseek.v3.2";

export const investigationTrace: Trace = {
  type: "trace",
  trace_id: "4bf92f3577b34da6a3ce929d0e0e4736",
  total_ms: 11350,
  cost_usd: 0.00758,
  model_calls: 4,
  tokens_in: 6750,
  tokens_out: 1160,
  truncated: 0,
  spans: [
    { name: "answer investigate", kind: "step", depth: 0, start_ms: 0, ms: 11350 },
    { name: "guardrail input", kind: "guardrail", depth: 1, start_ms: 5, ms: 40 },
    { name: "invoke_agent planner", kind: "agent", depth: 1, start_ms: 60, ms: 2400, detail: "plan · 4 tasks" },
    { name: `chat ${MODEL}`, kind: "model", depth: 2, start_ms: 80, ms: 2300, model: MODEL, tokens_in: 1850, tokens_out: 320, cost_usd: 0.00208 },
    { name: "invoke_agent sales", kind: "agent", depth: 1, start_ms: 2500, ms: 3900, detail: "task t2 · done" },
    { name: `chat ${MODEL}`, kind: "model", depth: 2, start_ms: 2520, ms: 1800, model: MODEL, tokens_in: 1400, tokens_out: 210, cost_usd: 0.0015 },
    { name: "execute_tool governed_sql", kind: "tool", depth: 2, start_ms: 4350, ms: 950 },
    { name: "execute_tool governed_sql", kind: "tool", depth: 2, start_ms: 5320, ms: 880 },
    { name: "invoke_agent forecast", kind: "agent", depth: 1, start_ms: 2510, ms: 2100, detail: "task t3 · done" },
    { name: "execute_tool forecast_band", kind: "tool", depth: 2, start_ms: 2530, ms: 640 },
    { name: `chat ${MODEL}`, kind: "model", depth: 2, start_ms: 3190, ms: 1400, model: MODEL, tokens_in: 900, tokens_out: 150, cost_usd: 0.001 },
    { name: "invoke_agent documents", kind: "agent", depth: 1, start_ms: 2515, ms: 3100, detail: "task t4 · failed" },
    { name: "execute_tool retrieve", kind: "tool", depth: 2, start_ms: 2540, ms: 3000, error: "ReadTimeout" },
    { name: "check numbers", kind: "step", depth: 1, start_ms: 6450, ms: 120 },
    { name: "invoke_agent writer", kind: "agent", depth: 1, start_ms: 6600, ms: 4600 },
    { name: `chat ${MODEL}`, kind: "model", depth: 2, start_ms: 6620, ms: 4500, model: MODEL, tokens_in: 2600, tokens_out: 480, cost_usd: 0.003 },
    { name: "guardrail output", kind: "guardrail", depth: 1, start_ms: 11250, ms: 60 },
  ],
};

/** A one-query answer's trace: small, no agents. */
export const sqlTrace: Trace = {
  type: "trace",
  trace_id: "0af7651916cd43dd8448eb211c80319c",
  total_ms: 2444,
  cost_usd: 0.00025864,
  model_calls: 2,
  tokens_in: 2100,
  tokens_out: 140,
  truncated: 0,
  spans: [
    { name: "answer sql", kind: "step", depth: 0, start_ms: 0, ms: 2444 },
    { name: "chat google.gemma-3-12b-it", kind: "model", depth: 1, start_ms: 20, ms: 1300, model: "google.gemma-3-12b-it", tokens_in: 1500, tokens_out: 90, cost_usd: 0.00017 },
    { name: "execute_tool governed_sql", kind: "tool", depth: 1, start_ms: 1330, ms: 210 },
    { name: "chat google.gemma-3-12b-it", kind: "model", depth: 1, start_ms: 1550, ms: 850, model: "google.gemma-3-12b-it", tokens_in: 600, tokens_out: 50, cost_usd: 0.00008864 },
    { name: "check numbers", kind: "step", depth: 1, start_ms: 2405, ms: 30 },
  ],
};

const row = (key: string, at: string, route: string, status: string, seconds: number, cost_usd: number, spans: number, model_calls: number, error = false) => ({
  key, at, route, status, seconds, cost_usd, error, spans, model_calls,
});

const SLOW = row("inv-20261217T091502Z-a1", "2026-12-17T09:15:02Z", "investigate", "answered", 11.35, 0.00758, 17, 4);
const FAILED = row("ask-20261217T094410Z-b2", "2026-12-17T09:44:10Z", "documents", "error", 3.1, 0.0001, 6, 1, true);
const QUICK = row("ask-20261217T095930Z-c3", "2026-12-17T09:59:30Z", "sql", "answered", 2.44, 0.00025864, 5, 2);

/** GET /api/ops: the last 24 hours of this deployment. */
export const opsBody = {
  available: true,
  window_hours: 24,
  updated_at: "2026-12-17T10:00:00Z",
  totals: { answers: 42, errors: 1, p50_s: 2.6, p95_s: 11.2, cost_usd: 0.0391, model_calls: 97 },
  by_route: [
    { route: "sql", answers: 30, p50_s: 2.4, cost_usd: 0.0078 },
    { route: "investigate", answers: 4, p50_s: 10.9, cost_usd: 0.0301 },
    { route: "documents", answers: 8, p50_s: null, cost_usd: 0.0012 },
  ],
  slowest: [SLOW, FAILED, QUICK],
  recent: [QUICK, FAILED, SLOW],
};

/** GET /api/ops/trace/{key}, for the keys above. */
export const opsTraces: Record<string, { key: string; at: string; route: string; status: string; seconds: number; cost_usd: number; trace: Trace }> = {
  [SLOW.key]: { key: SLOW.key, at: SLOW.at, route: SLOW.route, status: SLOW.status, seconds: SLOW.seconds, cost_usd: SLOW.cost_usd, trace: investigationTrace },
  [QUICK.key]: { key: QUICK.key, at: QUICK.at, route: QUICK.route, status: QUICK.status, seconds: QUICK.seconds, cost_usd: QUICK.cost_usd, trace: sqlTrace },
};
