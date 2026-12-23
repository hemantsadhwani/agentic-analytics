import { beforeEach, describe, expect, it, vi } from "vitest";
import { byCategory, eventsFor, refusedForecast } from "@/fixtures/answers";
import { json, mockFetch, replay, sseText } from "./mock";
import { investigationAnswer, investigationEvents, partialAnswer, partialEvents, Q_DEC } from "@/fixtures/investigation";
import { MESSAGES, makeRunInput, resetAguiAvailability, runAgui, withProgress, type RunRequest, type RunSnapshot } from "./run";
import { readSse } from "@agentic/console-kit/sse";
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

describe("investigations (sub-agents, tagged steps, working snapshots)", () => {
  it("asks for live progress, keeps parallel agents apart, replaces working snapshots, ends only on RUN_FINISHED", async () => {
    const f = mockFetch({ "/api/agui": () => replay(investigationEvents(), { chunk: 11 }) });
    const { final, seen } = await collect(req(f, { input: makeRunInput(Q_DEC) }));
    // the opt-in rides in forwardedProps, next to what the caller put there
    expect((f.calls[0]!.body as { forwardedProps: unknown }).forwardedProps).toEqual({ progress: "1" });
    expect(final.status).toBe("done");
    expect(final.error).toBeNull();
    expect(final.state).toEqual(investigationAnswer);
    // five agents (the standard splits first), four of them running at once
    expect(final.agents.map((a) => [a.id, a.name, a.label, a.status])).toEqual([
      ["r-1:t1", "sales", "Sales analyst", "done"],
      ["r-1:t2", "sales", "Sales analyst", "done"],
      ["r-1:t3", "forecast", "Forecast check", "done"],
      ["r-1:t4", "documents", "Documents", "done"],
      ["r-1:t5", "sales", "Sales analyst", "done"],
    ]);
    expect(seen.some((s) => s.agents.filter((a) => a.status === "running").length === 4)).toBe(true);
    // steps keep their agent; the run's own steps have none
    expect(final.steps.filter((s) => !s.agent).map((s) => s.name)).toEqual(["understand", "measure", "plan", "follow_up", "write_answer", "check"]);
    expect(final.steps.filter((s) => s.agent === "r-1:t1").map((s) => s.name)).toEqual(["run_cut", "run_cut", "run_cut"]);
    expect(final.steps.filter((s) => s.agent === "r-1:t2").map((s) => s.name)).toEqual(["pick_cuts", "run_cut", "run_cut", "pick_drills", "run_cut"]);
    expect(final.steps.every((s) => s.status === "done")).toBe(true);
    // a step closes by name AND agent: t3's call_tool finished while t2 and t4 still ran
    const mid = seen.find((s) => s.agents.find((a) => a.id === "r-1:t3")?.status === "done")!;
    expect(mid.steps.filter((s) => s.status === "running").map((s) => [s.agent, s.name])).toEqual([
      ["r-1:t2", "pick_cuts"],
      ["r-1:t4", "retrieve"],
    ]);
    // working snapshots came first, each replacing the last; the run stayed running through them
    const workingSeen = seen.filter((s) => s.state?.status === "working");
    expect(workingSeen.length).toBeGreaterThan(3);
    expect(workingSeen.every((s) => s.status === "running")).toBe(true);
    expect(workingSeen.every((s) => s.state!.blocks.every((b) => b.type === "plan" || b.type === "finding"))).toBe(true);
    const counts = [...new Set(workingSeen.map((s) => s.state!.blocks.length))];
    expect(counts).toEqual([1, 2, 3, 4, 5, 6]); // the findings arrive one by one
  });

  it("a partial run: the failed agent is marked failed with its message; the answer is partial", async () => {
    const f = mockFetch({ "/api/agui": () => replay(partialEvents()) });
    const { final } = await collect(req(f, { input: makeRunInput(Q_DEC) }));
    expect(final.status).toBe("done");
    expect(final.agents.find((a) => a.id === "r-1:t4")).toMatchObject({ status: "failed", message: "Documents did not finish." });
    expect(final.state).toEqual(partialAnswer);
  });

  it("a stream that drops after a working snapshot is an error, never a finished answer", async () => {
    const f = mockFetch({ "/api/agui": () => replay(investigationEvents(), { dropAfter: 12 }) });
    const { final } = await collect(req(f, { input: makeRunInput(Q_DEC) }));
    expect(final.status).toBe("error");
    expect(final.error?.kind).toBe("dropped");
    expect(final.state?.status).toBe("working");
  });

  it("an older service without sub-agent events still works (untagged steps, one snapshot)", async () => {
    const f = mockFetch({ "/api/agui": () => replay(eventsFor(investigationAnswer)) });
    const { final } = await collect(req(f, { input: makeRunInput(Q_DEC) }));
    expect(final.status).toBe("done");
    expect(final.agents).toEqual([]);
    expect(final.state).toEqual(investigationAnswer);
  });

  it("withProgress keeps the caller's props and adds the opt-in", () => {
    const i = makeRunInput("q", { thread: "th-1" });
    expect(withProgress(i).forwardedProps).toEqual({ thread: "th-1", progress: "1" });
    expect(i.forwardedProps).toEqual({ thread: "th-1" }); // not changed in place
  });
});
