// Browser-side mocks for /config.json and /api/*: the page under test is the real build,
// served by `vite preview` with the strict CSP; only the network answers are recorded.
import { readFileSync } from "node:fs";
import path from "node:path";
import type { Page, Route } from "@playwright/test";
import { ALL, eventsFor } from "../../src/fixtures/answers";
import { investigationEvents, partialEvents } from "../../src/fixtures/investigation";
import { juneEvents } from "../../src/fixtures/demandReview";
import type { ReviewView } from "../../src/api/reviews";
import type { AnswerState } from "../../src/blocks/model";
import { sseText } from "../../src/agui/mock";
import { widenLetters } from "./wide_font";

export const AUTH = { domain: "https://aref-test.auth.ap-south-1.amazoncognito.com", client_id: "testclient", scope: "openid email profile", google: true };

const b64 = (o: object) => Buffer.from(JSON.stringify(o)).toString("base64url");
export const fakeJwt = (claims: object) => `${b64({ alg: "none" })}.${b64(claims)}.sig`;

/** Which fixture answers a question: by keyword, so every chip and test question has one. */
export function answerFor(q: string): AnswerState {
  const s = q.toLowerCase();
  if (/forecast/.test(s) && /(mountain bikes|dollars|does not exist)/.test(s)) return ALL.refusedForecast;
  if (/forecast/.test(s)) return ALL.forecastBand;
  if (/by year|each year/.test(s)) return ALL.byYear;
  if (/top five|five products/.test(s)) return ALL.compareFive;
  if (/canada/.test(s) && /vs|against/.test(s)) return ALL.canadaTile;
  if (/frame|document/.test(s)) return ALL.documents;
  if (/margin/.test(s)) return ALL.clarify;
  return { ...ALL.byCategory, question: q };
}

const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

/** One generated tower fixture (src/fixtures/tower/<name>.json). */
export const tower = (name: string) =>
  JSON.parse(readFileSync(path.resolve(import.meta.dirname, `../../src/fixtures/tower/${name}.json`), "utf-8")) as Record<string, unknown>;

/** The tower's reads: every page fixture, and each case with its board by id. */
async function mockTower(page: Page) {
  const boards = tower("boards_by_step");
  const pages: Record<string, unknown> = {
    "/api/tower/summary": tower("summary"),
    "/api/tower/cases": tower("cases"),
    "/api/tower/approvals": tower("approvals"),
    "/api/tower/audit": tower("audit"),
    "/api/agents": tower("agents"),
    "/api/quality": tower("quality"),
  };
  for (const [step, one] of Object.entries(tower("cases_by_step"))) {
    const address = `/api/tower/cases/${(one as { id: string }).id}`;
    pages[address] = one;
    pages[`${address}/board`] = boards[step];
  }
  await page.route(/\/api\/(tower\/.*|agents|quality)$/, (r) => {
    const body = pages[new URL(r.request().url()).pathname];
    return body ? json(r, body) : json(r, { error: "not_found", message: "No such thing here." }, 404);
  });
}

export type MockOptions = {
  signedIn?: false | { approver: boolean; name?: string };
  aguiMissing?: boolean;
  runError?: { message: string; code: string };
  reportStatus?: string[]; // statuses returned on successive GET /api/reports/{id}
  decision?: { status: number; body: unknown };
  reportHtml?: string;
  /** "Why did ...?" questions: the full investigation run (default) or the partial one */
  investigation?: "full" | "partial";
  /** health's `investigate` field: on with caps (default), off, or absent (an older service) */
  investigateHealth?: "on" | "off" | "absent";
  /** forecast reviews (ADR-0036): off by default (available: false); else what each call returns */
  reviews?: { lookup: ReviewView | null; afterAsk?: ReviewView; afterDecision?: ReviewView; decision?: { status: number; body: unknown } };
};

const INVESTIGATE_CAPS = { tasks_per_round: 6, rounds: 2, model_calls: 14, usd: 0.02, hard_stop_seconds: 75 };

/** An investigation's events with every snapshot carrying the question asked. */
function investigationFor(q: string, kind: "full" | "partial" | undefined, thread: string | null) {
  const events = kind === "partial" ? partialEvents() : /june/i.test(q) ? juneEvents() : investigationEvents();
  return events.map((e) =>
    e.type === "STATE_SNAPSHOT"
      ? { ...e, snapshot: { ...(e.snapshot as object), question: q, thread: (e.snapshot as { status: string }).status === "working" ? null : thread } }
      : e,
  );
}

export type Recorded = {
  agui: Record<string, unknown>[];
  ask: Record<string, unknown>[];
  meAgui: Record<string, unknown>[];
  decisions: unknown[];
  /** every call to the review routes: method, path and query, body, whether a token was sent */
  reviews: { method: string; path: string; body: unknown; signedIn: boolean }[];
};

export async function installMocks(page: Page, opt: MockOptions = {}): Promise<Recorded> {
  const rec: Recorded = { agui: [], ask: [], meAgui: [], decisions: [], reviews: [] };
  await widenLetters(page);
  await page.addInitScript(() => {
    (window as unknown as { __csp: string[] }).__csp = [];
    document.addEventListener("securitypolicyviolation", (e) => {
      (window as unknown as { __csp: string[] }).__csp.push(`${e.violatedDirective} ${e.blockedURI} ${e.sourceFile}:${e.lineNumber} ${e.sample}`);
    });
  });

  if (opt.signedIn) {
    const now = Math.floor(Date.now() / 1000);
    const user = {
      access_token: fakeJwt({ username: opt.signedIn.name ?? "tester", "cognito:groups": opt.signedIn.approver ? ["approver"] : [], exp: now + 3600 }),
      token_type: "Bearer",
      scope: AUTH.scope,
      profile: { sub: "u-1" },
      expires_at: now + 3600,
    };
    await page.addInitScript(
      ([k, v]) => sessionStorage.setItem(k, v),
      [`aref.auth.user:${AUTH.domain}:${AUTH.client_id}`, JSON.stringify(user)] as const,
    );
  }

  await page.route("**/config.json", (r) => json(r, { env: "dev", auth: AUTH }));
  await mockTower(page);
  const inv = opt.investigateHealth ?? "on";
  await page.route("**/api/health", (r) =>
    json(r, {
      ok: true,
      enabled: true,
      model: "bedrock-converse/google.gemma-3-12b-it",
      today: { calls: 9, call_cap: 300 },
      forecast_store: { have_copy: true, checked_seconds_ago: 5 },
      ...(inv === "absent" ? {} : { investigate: { enabled: inv === "on", planner_model: "deepseek.v3.2", caps: INVESTIGATE_CAPS } }),
    }),
  );

  const aguiReply = (body: Record<string, unknown>, thread: string | null) => {
    const msgs = body.messages as { content: string }[];
    const q = msgs[msgs.length - 1]?.content ?? "";
    if (opt.runError) {
      return sseText([{ type: "RUN_STARTED", threadId: "t", runId: "r" }, { type: "STEP_STARTED", stepName: "understand" }, { type: "STEP_FINISHED", stepName: "understand" }, { type: "RUN_ERROR", ...opt.runError }]);
    }
    if (/^why did/i.test(q)) return sseText(investigationFor(q, opt.investigation, thread), { keepAlive: true });
    const state = { ...answerFor(q), thread };
    return sseText(eventsFor(state), { keepAlive: true });
  };

  await page.route("**/api/agui", async (r) => {
    const body = r.request().postDataJSON() as Record<string, unknown>;
    rec.agui.push(body);
    if (opt.aguiMissing) return json(r, { error: "not_found" }, 404);
    return r.fulfill({ status: 200, contentType: "text/event-stream", body: aguiReply(body, null) });
  });
  await page.route("**/api/ask", async (r) => {
    const body = r.request().postDataJSON() as Record<string, unknown>;
    rec.ask.push(body);
    return json(r, {
      status: "answered",
      question: body.question,
      text: "Internet sales were $668241.53 for Accessories, $15359502.36 for Bikes, and $323806.45 for Clothing.",
      columns: ["EnglishProductCategoryName", "internet_sales"],
      rows: [["Accessories", 668241.53], ["Bikes", 15359502.36], ["Clothing", 323806.45]],
      route: "sql",
      sql: "SELECT ...",
      check: { ok: true, numbers_checked: 3, unsupported: [] },
      citations: [],
      options: [],
      model: "m",
      cost_usd: 0.00025864,
      latency_ms: 2444,
    });
  });

  // signed-in routes
  await page.route("**/api/me/agui", async (r) => {
    const body = r.request().postDataJSON() as Record<string, unknown>;
    rec.meAgui.push(body);
    const fp = (body.forwardedProps ?? {}) as { thread?: string };
    return r.fulfill({ status: 200, contentType: "text/event-stream", body: aguiReply(body, fp.thread ?? "th-new") });
  });
  await page.route("**/api/me/threads", (r) => json(r, { threads: [{ id: "th-1", title: "Internet sales in Canada", turns: 2 }] }));
  await page.route("**/api/me/threads/*", (r) =>
    json(r, {
      title: "Internet sales in Canada",
      turns: [
        { message: "What were internet sales in Canada in 2013?", standalone: "What were internet sales in Canada in 2013?", status: "answered", text: "Internet sales in Canada were $1,000.00 in 2013." },
        { message: "and France?", standalone: "What were internet sales in France in 2013?", status: "answered", text: "Internet sales in France were $2,000.00 in 2013." },
      ],
    }),
  );
  await page.route("**/api/me/memory", (r) => json(r, { text: "MB38 = Mountain-200 Black, 38\ndefault scope: Canada" }));

  const reports = [
    { thread: "rep-1", status: "paused", mine: false, started_by: "u-2", started_by_name: "Asha", started_at: "2026-12-05T13:21:00Z" },
    { thread: "rep-0", status: "approved", mine: true, started_by: "u-1", started_at: "2026-12-04T09:05:00Z" },
  ];
  let polls = 0;
  await page.route("**/api/reports", (r) => json(r, { you: { name: opt.signedIn ? (opt.signedIn.name ?? "tester") : "you" }, skills: ["monthly-business-review", "quarterly-business-review"], reports }));
  await page.route("**/api/reports/run", (r) => json(r, { thread: "rep-2", status: "queued" }, 202));
  await page.route(/\/api\/reports\/[^/]+\/decision$/, async (r) => {
    rec.decisions.push(r.request().postDataJSON());
    const d = opt.decision ?? { status: 200, body: { status: "approved" } };
    return json(r, d.body, d.status);
  });
  await page.route(/\/api\/reports\/[^/]+$/, (r) => {
    const id = decodeURIComponent(new URL(r.request().url()).pathname.split("/").pop() ?? "");
    if (id === "run") return r.fallback();
    const seq = opt.reportStatus ?? ["paused"];
    const status = seq[Math.min(polls++, seq.length - 1)];
    return json(r, {
      thread: id,
      status,
      skill: "monthly-business-review",
      mine: id === "rep-2",
      started_by: "u-2",
      started_by_name: "Asha",
      summary: status === "paused" || status === "approved" ? { sections: 7, numbers_checked: 52, unverified: 0, llm_calls: 8, usd: 0.0041 } : null,
      html: status === "queued" || status === "running" ? "" : opt.reportHtml ?? "<!doctype html><html lang=\"en\"><head><title>Monthly business review</title></head><body><main><h1>Monthly business review</h1><p>Sales were 52.</p></main></body></html>",
    });
  });
  // forecast reviews by the demand-planning agent (ADR-0036)
  let current: ReviewView | null = opt.reviews?.lookup ?? null;
  await page.route(/\/api\/(me\/)?reviews(\/.*)?(\?.*)?$/, (r) => {
    const req = r.request();
    const u = new URL(req.url());
    rec.reviews.push({ method: req.method(), path: u.pathname + u.search, body: req.postDataJSON(), signedIn: !!req.headers()["authorization"] });
    if (!opt.reviews) return json(r, { available: false, review: null });
    if (req.method() === "POST" && u.pathname === "/api/me/reviews") {
      current = opt.reviews.afterAsk ?? current;
      return json(r, { available: true, review: current }, 202);
    }
    if (req.method() === "POST" && u.pathname.endsWith("/decision")) {
      if (opt.reviews.decision) return json(r, opt.reviews.decision.body, opt.reviews.decision.status);
      current = opt.reviews.afterDecision ?? current;
      return json(r, { available: true, review: current });
    }
    return json(r, { available: true, review: current });
  });
  return rec;
}

export async function cspViolations(page: Page): Promise<string[]> {
  return page.evaluate(() => (window as unknown as { __csp: string[] }).__csp ?? []);
}
