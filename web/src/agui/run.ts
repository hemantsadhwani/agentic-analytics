// One AG-UI run: POST the RunAgentInput, read the event stream, fold it into a snapshot the
// page draws. Steps show live; blocks appear ONLY from STATE_SNAPSHOT (the service sends it
// after the checker passed). Text-message token events are ignored by design (ADR-0029).
//
// Fallback: when the AG-UI route is absent (404, or 503 "not_set_up": an image built without
// the AG-UI package; on /api/me/agui it can also mean sign-in is off, and then the old route
// answers the same 503, which is shown) the run calls the old JSON route once and lays the answer out
// with `compat.ts` (text, table, no charts). The miss is remembered for the page's lifetime.
//
// Investigations (ADR-0035): the run asks for live progress (`forwardedProps.progress = "1"`).
// Each task an investigation runs arrives as a sub-agent (SUBAGENT_STARTED, then SUBAGENT_FINISHED
// or SUBAGENT_ERROR); the steps inside a task carry its `subagentRunId`. Snapshots with status
// "working" (the plan and the findings so far) replace each other; only RUN_FINISHED ends the run.
import { EventType } from "@ag-ui/core";
import { inPlainWords } from "@/api/client";
import type { components } from "@/api/schema";
import { isAnswerState, type AnswerState } from "@/blocks/model";
import { readSse } from "@agentic/console-kit/sse";

export type RunInput = components["schemas"]["RunAgentInput"];
/** One stage the core ran. `agent`: the sub-agent run it belongs to (an investigation's task);
 *  null for the run's own steps. */
export type Step = {
  id: number;
  name: string;
  status: "running" | "done";
  agent?: string | null;
  /** when this page received the step's start and end (`performance.now()`, ms): the page's own clock */
  t0?: number;
  t1?: number;
};
/** One task of an investigation, as the stream announced it. `name`: the agent (sales,
 *  forecast, documents, relationships); `label`: its plain name ("Sales analyst"). */
export type SubAgent = {
  id: string;
  name: string;
  label: string;
  status: "running" | "done" | "failed";
  message?: string;
  /** how many steps the run had shown when this one started: places it among the run's own steps */
  at: number;
  /** when this page received SUBAGENT_STARTED and SUBAGENT_FINISHED/ERROR (`performance.now()`, ms) */
  t0?: number;
  t1?: number;
};
export type RunStatus = "idle" | "running" | "done" | "error";
export type RunErrorInfo = {
  kind: "http" | "run" | "network" | "dropped" | "protocol";
  message: string;
  code?: string | number;
};
export type RunSnapshot = {
  steps: Step[];
  /** Sub-agents in the order they started (investigations only; empty otherwise). */
  agents: SubAgent[];
  state: AnswerState | null;
  status: RunStatus;
  error: RunErrorInfo | null;
  mode: "agui" | "compat" | null;
  /** Signed-in chat: the follow-up rewritten as one full question (compat route only sends it). */
  readAs: string | null;
  /** when the run started and ended, as this page saw it (`performance.now()`, ms) */
  startedAt: number | null;
  endedAt: number | null;
};

export const IDLE: RunSnapshot = { steps: [], agents: [], state: null, status: "idle", error: null, mode: null, readAs: null, startedAt: null, endedAt: null };

const now = () => (globalThis.performance?.now ? globalThis.performance.now() : Date.now());

export type RunRequest = {
  endpoint: string;
  fallback: string;
  input: RunInput;
  fallbackBody: unknown;
  adapt: (body: unknown) => { state: AnswerState; readAs?: string | null };
  headers?: () => Record<string, string> | Promise<Record<string, string>>;
  onUnauthorized?: () => void;
  fetchImpl?: typeof fetch;
  signal?: AbortSignal;
};

export const MESSAGES = {
  network: "Could not reach the API. Try again in a moment.",
  dropped: "The connection dropped before the answer finished. Try again.",
  protocol: "The answer arrived in a shape this page cannot read.",
  generic: "Something went wrong.",
};

const missing = new Set<string>();
/** Tests only: forget which AG-UI routes were missing. */
export function resetAguiAvailability() {
  missing.clear();
}

let nextStepId = 1;

/** A RunAgentInput with one user message. The service reads only the last user message and
 *  forwardedProps (metric, thread), and caps a body at 4 KB, so no history is sent. */
export function makeRunInput(text: string, forwarded: Record<string, string> = {}, threadId?: string): RunInput {
  const id = () => (globalThis.crypto?.randomUUID ? globalThis.crypto.randomUUID() : `id-${Date.now()}-${nextStepId++}`);
  return {
    threadId: threadId ?? id(),
    runId: id(),
    state: {},
    messages: [{ id: id(), role: "user", content: text }],
    tools: [],
    context: [],
    forwardedProps: forwarded,
  } as RunInput;
}

async function problem(res: Response): Promise<{ message: string; error?: string }> {
  try {
    const j = (await (await inPlainWords(res)).json()) as { message?: unknown; error?: unknown };
    return {
      message: typeof j.message === "string" && j.message ? j.message : MESSAGES.generic,
      error: typeof j.error === "string" ? j.error : undefined,
    };
  } catch {
    return { message: MESSAGES.generic };
  }
}

/** The run's input with the live-progress opt-in added (the service ignores keys it does not know). */
export function withProgress(input: RunInput): RunInput {
  const fp = input.forwardedProps;
  const props = fp && typeof fp === "object" && !Array.isArray(fp) ? (fp as Record<string, unknown>) : {};
  return { ...input, forwardedProps: { ...props, progress: "1" } } as RunInput;
}

const str = (v: unknown) => (typeof v === "string" && v ? v : null);

function isAbort(e: unknown) {
  return e instanceof DOMException && e.name === "AbortError";
}

export async function runAgui(req: RunRequest, emit: (s: RunSnapshot) => void): Promise<RunSnapshot> {
  const doFetch = req.fetchImpl ?? globalThis.fetch.bind(globalThis);
  let snap: RunSnapshot = { ...IDLE, status: "running", startedAt: now() };
  const set = (patch: Partial<RunSnapshot>) => {
    snap = { ...snap, ...patch };
    emit(snap);
    return snap;
  };
  emit(snap);
  const headers = { ...(req.headers ? await req.headers() : {}) };

  const fail = (error: RunErrorInfo) => set({ status: "error", error, endedAt: now() });

  async function compat(): Promise<RunSnapshot> {
    set({ mode: "compat" });
    let res: Response;
    try {
      res = await doFetch(req.fallback, {
        method: "POST",
        headers: { ...headers, "content-type": "application/json" },
        body: JSON.stringify(req.fallbackBody),
        signal: req.signal,
      });
    } catch (e) {
      if (isAbort(e)) return snap;
      return fail({ kind: "network", message: MESSAGES.network });
    }
    if (res.status === 401) req.onUnauthorized?.();
    if (!res.ok) {
      const p = await problem(res);
      return fail({ kind: "http", message: p.message, code: res.status });
    }
    let body: unknown;
    try {
      body = await res.json();
    } catch {
      return fail({ kind: "protocol", message: MESSAGES.protocol });
    }
    const { state, readAs } = req.adapt(body);
    return set({ state, readAs: readAs ?? null, status: "done", endedAt: now() });
  }

  if (missing.has(req.endpoint)) return compat();

  let res: Response;
  try {
    res = await doFetch(req.endpoint, {
      method: "POST",
      headers: { ...headers, "content-type": "application/json", accept: "text/event-stream" },
      body: JSON.stringify(withProgress(req.input)),
      signal: req.signal,
    });
  } catch (e) {
    if (isAbort(e)) return snap;
    return fail({ kind: "network", message: MESSAGES.network });
  }

  if (res.status === 404) {
    missing.add(req.endpoint);
    return compat();
  }
  if (!res.ok) {
    const p = await problem(res.clone());
    if (res.status === 503 && p.error === "not_set_up") {
      missing.add(req.endpoint);
      return compat();
    }
    if (res.status === 401) req.onUnauthorized?.();
    return fail({ kind: "http", message: p.message, code: res.status });
  }
  if (!res.body) return fail({ kind: "protocol", message: MESSAGES.protocol });

  set({ mode: "agui" });
  let finished = false;
  try {
    for await (const msg of readSse(res.body)) {
      let ev: Record<string, unknown>;
      try {
        ev = JSON.parse(msg.data) as Record<string, unknown>;
      } catch {
        continue; // not JSON: not an AG-UI event
      }
      const type = (ev.type as string | undefined) ?? msg.event;
      switch (type) {
        case EventType.RUN_STARTED:
          break;
        case EventType.STEP_STARTED:
          set({ steps: [...snap.steps, { id: nextStepId++, name: String(ev.stepName ?? ""), status: "running", agent: str(ev.subagentRunId), t0: now() }] });
          break;
        case EventType.STEP_FINISHED: {
          const name = String(ev.stepName ?? "");
          const agent = str(ev.subagentRunId);
          const i = snap.steps.findLastIndex((s) => s.name === name && s.status === "running" && (s.agent ?? null) === agent);
          if (i >= 0) set({ steps: snap.steps.map((s, j) => (j === i ? { ...s, status: "done", t1: now() } : s)) });
          break;
        }
        case EventType.SUBAGENT_STARTED: {
          const id = str(ev.subagentRunId);
          if (!id) break;
          const name = str(ev.name) ?? "agent";
          set({ agents: [...snap.agents.filter((a) => a.id !== id), { id, name, label: str(ev.description) ?? name, status: "running", at: snap.steps.length, t0: now() }] });
          break;
        }
        case EventType.SUBAGENT_FINISHED:
        case EventType.SUBAGENT_ERROR: {
          const id = str(ev.subagentRunId);
          if (!id) break;
          const failed = type === EventType.SUBAGENT_ERROR;
          const t = now();
          set({
            agents: snap.agents.map((a) =>
              a.id === id ? { ...a, status: failed ? "failed" : "done", t1: t, ...(failed && str(ev.message) ? { message: str(ev.message)! } : {}) } : a,
            ),
            // the service closes a sub-agent's steps before it; this only guards an older stream
            steps: snap.steps.map((s) => (s.agent === id && s.status === "running" ? { ...s, status: "done", t1: t } : s)),
          });
          break;
        }
        case EventType.STATE_SNAPSHOT:
          // a later snapshot replaces the earlier one; a "working" one never ends the run
          if (isAnswerState(ev.snapshot)) set({ state: ev.snapshot });
          else return fail({ kind: "protocol", message: MESSAGES.protocol });
          break;
        case EventType.RUN_FINISHED:
          finished = true;
          return set({ status: "done", endedAt: now() });
        case EventType.RUN_ERROR:
          finished = true;
          return fail({
            kind: "run",
            message: typeof ev.message === "string" && ev.message ? ev.message : MESSAGES.generic,
            code: typeof ev.code === "string" ? ev.code : undefined,
          });
        default:
          break; // text-message, tool-call and other events are not drawn (no tokens before the checker)
      }
    }
  } catch (e) {
    if (isAbort(e)) return snap;
    return fail({ kind: "dropped", message: MESSAGES.dropped });
  }
  if (!finished) return fail({ kind: "dropped", message: MESSAGES.dropped });
  return snap;
}
