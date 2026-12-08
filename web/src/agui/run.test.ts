import { beforeEach, describe, expect, it, vi } from "vitest";
import { byCategory, eventsFor, refusedForecast } from "@/fixtures/answers";
import { json, mockFetch, replay, sseText } from "./mock";
import { MESSAGES, makeRunInput, resetAguiAvailability, runAgui, type RunRequest, type RunSnapshot } from "./run";
import { readSse } from "./sse";
import { compatState } from "./compat";

const realAnswer = {
  status: "answered",
  question: "What were internet sales by product category in 2013?",
  text: "Internet sales were $668241.53 for Accessories, $15359502.36 for Bikes, and $323806.45 for Clothing.",
  columns: ["EnglishProductCategoryName", "internet_sales"],
  rows: [["Accessories", 668241.53], ["Bikes", 15359502.36], ["Clothing", 323806.45]],
  route: "sql",
  sql: "SELECT ...",
  check: { ok: true, numbers_checked: 3, unsupported: [] },
  citations: [],
  options: [],
  understood: [],
  assumptions: [],
  model: "m",
  cost_usd: 0.00025864,
  latency_ms: 2444,
  rows_truncated: false,
};

function req(f: typeof fetch, over: Partial<RunRequest> = {}): RunRequest {
  return {
    endpoint: "/api/agui",
    fallback: "/api/ask",
    input: makeRunInput("What were internet sales by product category in 2013?"),
    fallbackBody: { question: "What were internet sales by product category in 2013?" },
    adapt: (b) => ({ state: compatState(b) }),
    fetchImpl: f,
    ...over,
  };
}

async function collect(r: RunRequest) {
  const seen: RunSnapshot[] = [];
  const final = await runAgui(r, (s) => seen.push(s));
  return { final, seen };
}

beforeEach(() => resetAguiAvailability());

describe("SSE reader", () => {
  it("joins chunks, skips keep-alive comments, handles CRLF", async () => {
    const text = ": working\r\n\r\ndata: {\"a\":1}\r\n\r\nevent: x\ndata: line1\ndata: line2\n\n";
    const body = new Response(text).body!;
    const out = [];
    for await (const m of readSse(body)) out.push(m);
    expect(out).toEqual([{ event: undefined, data: '{"a":1}' }, { event: "x", data: "line1\nline2" }]);
  });
});

describe("runAgui against a replayed stream", () => {
  it("happy path: RunAgentInput body, live steps, blocks only from STATE_SNAPSHOT, done", async () => {
    const f = mockFetch({ "/api/agui": () => replay(eventsFor(byCategory), { chunk: 7 }) });
    const { final, seen } = await collect(req(f));
    expect(final.status).toBe("done");
    expect(final.mode).toBe("agui");
    expect(final.error).toBeNull();
    expect(final.state).toEqual(byCategory);
    expect(final.steps.map((s) => [s.name, s.status])).toEqual(
      ["understand", "resolve_dates", "write_sql", "run_sql", "write_answer", "check"].map((n) => [n, "done"]),
    );
    // steps were visible before any block: every snapshot with a running step had no state yet
    const firstRunning = seen.find((s) => s.steps.some((x) => x.status === "running"));
    expect(firstRunning?.state).toBeNull();
    const firstWithState = seen.findIndex((s) => s.state);
    expect(seen.slice(0, firstWithState).every((s) => s.state === null)).toBe(true);
    // the body is a RunAgentInput with ONE user message and empty state/tools/context
    const body = f.calls[0]!.body as Record<string, unknown>;
    expect(body).toMatchObject({ state: {}, tools: [], context: [], forwardedProps: {} });
    expect(body.messages).toEqual([expect.objectContaining({ role: "user", content: "What were internet sales by product category in 2013?" })]);
    expect(typeof body.threadId).toBe("string");
    expect(typeof body.runId).toBe("string");
  });

  it("a repeated stage (repair) shows twice and each closes", async () => {
    const events = [
      { type: "RUN_STARTED", threadId: "t", runId: "r" },
      { type: "STEP_STARTED", stepName: "write_sql" },
      { type: "STEP_FINISHED", stepName: "write_sql" },
      { type: "STEP_STARTED", stepName: "run_sql" },
      { type: "STEP_FINISHED", stepName: "run_sql" },
      { type: "STEP_STARTED", stepName: "write_sql" },
      { type: "STEP_FINISHED", stepName: "write_sql" },
      { type: "STATE_SNAPSHOT", snapshot: byCategory },
      { type: "RUN_FINISHED", threadId: "t", runId: "r" },
    ];
    const f = mockFetch({ "/api/agui": () => replay(events) });
    const { final } = await collect(req(f));
    expect(final.steps.map((s) => s.name)).toEqual(["write_sql", "run_sql", "write_sql"]);
    expect(final.steps.every((s) => s.status === "done")).toBe(true);
  });

  it("RUN_ERROR: the service's message, no blocks", async () => {
    const events = [
      { type: "RUN_STARTED", threadId: "t", runId: "r" },
      { type: "STEP_STARTED", stepName: "understand" },
      { type: "STEP_FINISHED", stepName: "understand" },
      { type: "RUN_ERROR", message: "Today's budget is used up. The page pauses until midnight UTC.", code: "budget" },
    ];
    const f = mockFetch({ "/api/agui": () => replay(events) });
    const { final } = await collect(req(f));
    expect(final.status).toBe("error");
    expect(final.state).toBeNull();
    expect(final.error).toEqual({ kind: "run", message: "Today's budget is used up. The page pauses until midnight UTC.", code: "budget" });
  });

  it("a dropped connection (no RUN_FINISHED) is an error, not an answer", async () => {
    const f = mockFetch({ "/api/agui": () => replay(eventsFor(byCategory), { dropAfter: 4 }) });
    const { final } = await collect(req(f));
    expect(final.status).toBe("error");
    expect(final.error?.kind).toBe("dropped");
    expect(final.error?.message).toBe(MESSAGES.dropped);
    expect(final.state).toBeNull();
    expect(final.steps.length).toBeGreaterThan(0);
  });

  it("a network error mid-stream is a dropped connection", async () => {
    const f = mockFetch({ "/api/agui": () => replay(eventsFor(byCategory), { dropAfter: 3, error: true }) });
    const { final } = await collect(req(f));
    expect(final.error?.kind).toBe("dropped");
  });

  it("the API cannot be reached: the old page's sentence", async () => {
    const f = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    }) as unknown as typeof fetch;
    const { final } = await collect(req(f));
    expect(final.error).toEqual({ kind: "network", message: "Could not reach the API. Try again in a moment." });
  });

  it("an HTTP error (400) shows the Problem message", async () => {
    const f = mockFetch({ "/api/agui": () => json({ error: "bad_request", message: "messages: send a user message." }, 400) });
    const { final } = await collect(req(f));
    expect(final.error).toEqual({ kind: "http", message: "messages: send a user message.", code: 400 });
  });

  it("a snapshot of the wrong shape is refused", async () => {
    const f = mockFetch({
      "/api/agui": () => replay([{ type: "RUN_STARTED" }, { type: "STATE_SNAPSHOT", snapshot: { blocks: "nope" } }, { type: "RUN_FINISHED" }]),
    });
    const { final } = await collect(req(f));
    expect(final.error?.kind).toBe("protocol");
    expect(final.state).toBeNull();
  });

  it("text-message token events are ignored", async () => {
    const events = [
      { type: "RUN_STARTED" },
      { type: "TEXT_MESSAGE_START", messageId: "m", role: "assistant" },
      { type: "TEXT_MESSAGE_CONTENT", messageId: "m", delta: "unchecked words 999" },
      { type: "STATE_SNAPSHOT", snapshot: refusedForecast },
      { type: "RUN_FINISHED" },
    ];
    const f = mockFetch({ "/api/agui": () => replay(events) });
    const { final } = await collect(req(f));
    expect(final.state).toEqual(refusedForecast);
    expect(JSON.stringify(final)).not.toContain("unchecked words");
  });

  it("404 on /api/agui: falls back to /api/ask once, text + table, no chart; remembers the miss", async () => {
    const f = mockFetch({ "/api/ask": () => json(realAnswer) });
    const { final } = await collect(req(f));
    expect(final.mode).toBe("compat");
    expect(final.status).toBe("done");
    expect(final.state?.blocks.map((b) => b.type)).toEqual(["summary", "table", "working"]);
    expect(f.calls.map((c) => c.url)).toEqual(["/api/agui", "/api/ask"]);
    expect(f.calls[1]!.body).toEqual({ question: "What were internet sales by product category in 2013?" });
    await collect(req(f));
    expect(f.calls.map((c) => c.url)).toEqual(["/api/agui", "/api/ask", "/api/ask"]);
  });

  it("503 not_set_up (image without AG-UI) falls back too", async () => {
    const f = mockFetch({
      "/api/agui": () => json({ error: "not_set_up", message: "AG-UI is not installed here." }, 503),
      "/api/ask": () => json(realAnswer),
    });
    const { final } = await collect(req(f));
    expect(final.mode).toBe("compat");
    expect(final.state?.blocks[0]).toMatchObject({ type: "summary", checked: true });
  });

  it("compat: a 429 from /api/ask keeps its message", async () => {
    const f = mockFetch({ "/api/ask": () => json({ error: "budget", message: "Today's budget is used up." }, 429) });
    const { final } = await collect(req(f));
    expect(final.error).toEqual({ kind: "http", message: "Today's budget is used up.", code: 429 });
  });

  it("401 calls the sign-out handler", async () => {
    const on = vi.fn();
    const f = mockFetch({ "/api/me/agui": () => json({ error: "not_signed_in" }, 401) });
    await collect(req(f, { endpoint: "/api/me/agui", fallback: "/api/me/ask", onUnauthorized: on }));
    expect(on).toHaveBeenCalledOnce();
  });

  it("a newer run aborts the older one quietly", async () => {
    const ctrl = new AbortController();
    const f = (async (_u: RequestInfo | URL, init?: RequestInit) => {
      await new Promise((r) => setTimeout(r, 5));
      if (init?.signal?.aborted) throw new DOMException("aborted", "AbortError");
      return replay(eventsFor(byCategory));
    }) as typeof fetch;
    const p = runAgui({ ...req(f), signal: ctrl.signal }, () => {});
    ctrl.abort();
    const final = await p;
    expect(final.error).toBeNull();
  });

  it("encodes as the service does", () => {
    expect(sseText([{ type: "RUN_STARTED" }])).toBe('data: {"type":"RUN_STARTED"}\n\n');
  });
});

describe("makeRunInput", () => {
  it("puts metric / thread in forwardedProps and stays under the 4 KB body cap", () => {
    const i = makeRunInput("x".repeat(300), { metric: "gross_margin_pct", thread: "th-1" });
    expect(i.forwardedProps).toEqual({ metric: "gross_margin_pct", thread: "th-1" });
    expect(new TextEncoder().encode(JSON.stringify(i)).length).toBeLessThan(4096);
  });
});
