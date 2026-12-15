// READERS for responses the service does not declare in openapi.json yet: /api/health,
// /api/me/threads, /api/me/threads/{thread}, /api/me/memory, /api/reports,
// /api/reports/{thread}, /api/reports/run, the decision. Their 200 bodies are `unknown` in the
// generated schema (the routes return a raw Response), so they are read field by field with a
// type check, never cast. When the service declares response models, `npm run gen` types them
// and these readers can go. The field names are the ones web.js / app.js read.

type O = Record<string, unknown>;
const obj = (v: unknown): O => (typeof v === "object" && v !== null && !Array.isArray(v) ? (v as O) : {});
const list = (v: unknown): O[] => (Array.isArray(v) ? v.map(obj) : []);
const s = (v: unknown): string => (typeof v === "string" ? v : v === null || v === undefined ? "" : String(v));
const n = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

/** The caps one investigation is held to, as the service reads them (health `investigate.caps`). */
export type InvestigateCaps = { tasksPerRound: number; rounds: number; modelCalls: number; usd: number; hardStopSeconds: number };
export type Health = {
  enabled: boolean;
  calls: number | null;
  callCap: number | null;
  noForecastStore: boolean;
  /** Investigations on (true), off (false), or the service does not say (null: an older service). */
  investigate: boolean | null;
  /** null: the service does not send its caps (the page then shows plain counts). */
  investigateCaps: InvestigateCaps | null;
};
function readCaps(v: unknown): InvestigateCaps | null {
  const c = obj(v);
  const caps = { tasksPerRound: n(c.tasks_per_round), rounds: n(c.rounds), modelCalls: n(c.model_calls), usd: n(c.usd), hardStopSeconds: n(c.hard_stop_seconds) };
  return Object.values(caps).every((x) => x !== null && x > 0) ? (caps as InvestigateCaps) : null;
}
export function readHealth(v: unknown): Health {
  const h = obj(v);
  const t = obj(h.today);
  const fs = obj(h.forecast_store);
  const inv = h.investigate;
  const invEnabled = typeof inv === "boolean" ? inv : obj(inv).enabled;
  return {
    enabled: h.enabled !== false,
    calls: n(t.calls),
    callCap: n(t.call_cap),
    noForecastStore: fs.have_copy === false && fs.checked_seconds_ago !== null && fs.checked_seconds_ago !== undefined,
    investigate: typeof invEnabled === "boolean" ? invEnabled : null,
    investigateCaps: readCaps(obj(inv).caps),
  };
}

export type ThreadSummary = { id: string; title: string; turns: number };
export function readThreads(v: unknown): ThreadSummary[] {
  return list(obj(v).threads).map((t) => ({ id: s(t.id), title: s(t.title), turns: n(t.turns) ?? 0 }));
}

export type PastTurn = { message: string; standalone: string; status: string; text: string };
export type ThreadDetail = { title: string; turns: PastTurn[] };
export function readThread(v: unknown): ThreadDetail {
  const t = obj(v);
  return {
    title: s(t.title),
    turns: list(t.turns).map((x) => ({ message: s(x.message), standalone: s(x.standalone), status: s(x.status), text: s(x.text) })),
  };
}

export function readMemory(v: unknown): string {
  return s(obj(v).text);
}

export type ReportRow = {
  thread: string;
  status: string;
  mine: boolean;
  startedBy: string;
  startedAt: string;
};
export type ReportList = { you: string | null; skills: string[]; reports: ReportRow[] };
export function readReports(v: unknown): ReportList {
  const j = obj(v);
  const you = obj(j.you);
  return {
    you: typeof you.name === "string" && you.name ? you.name : null,
    skills: Array.isArray(j.skills) ? j.skills.map(s) : [],
    reports: list(j.reports).map((r) => ({
      thread: s(r.thread),
      status: s(r.status),
      mine: r.mine === true,
      startedBy: s(r.started_by_name) || s(r.started_by),
      startedAt: s(r.started_at),
    })),
  };
}

export type ReportSummary = { sections: number | null; numbersChecked: number | null; unverified: number | null; llmCalls: number | null; usd: number | null };
export type ReportRun = {
  thread: string;
  status: string;
  skill: string;
  mine: boolean;
  startedBy: string;
  summary: ReportSummary | null;
  error: string;
  decidedBy: string;
  html: string;
};
export function readReport(v: unknown): ReportRun {
  const r = obj(v);
  const sm = r.summary ? obj(r.summary) : null;
  return {
    thread: s(r.thread),
    status: s(r.status),
    skill: s(r.skill),
    mine: r.mine === true,
    startedBy: s(r.started_by_name) || s(r.started_by),
    summary: sm
      ? { sections: n(sm.sections), numbersChecked: n(sm.numbers_checked), unverified: n(sm.unverified), llmCalls: n(sm.llm_calls), usd: n(sm.usd) }
      : null,
    error: s(r.error),
    decidedBy: s(r.decided_by_name) || s(r.decided_by),
    html: s(r.html),
  };
}

export function readMessage(v: unknown, fallback: string): string {
  const m = obj(v).message;
  return typeof m === "string" && m ? m : fallback;
}

export function readThreadId(v: unknown): string | null {
  const t = obj(v).thread;
  return typeof t === "string" && t ? t : null;
}
