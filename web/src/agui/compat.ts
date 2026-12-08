// COMPATIBILITY PATH. Used only when the service has no AG-UI route (it answers 404, or 503
// "not_set_up" on an image built without the AG-UI package). The page then calls the old
// JSON route (/api/ask, /api/me/ask) and lays its fields out as blocks.
//
// It follows blocks.py `blocks_from_answer` EXCEPT the chart rules: no tile, bars, line or band
// is made here, ever. The answer's text becomes one Summary, its rows one Table; the fields the
// old page already showed (clarifying options, citations, the working) are copied into the
// matching blocks so that "Asks back", "Refuses" and "Show the work" keep working. Nothing is
// computed: every value is copied from the body.
import type {
  AnswerState,
  Block,
  Check,
  Choice,
  UnderstoodLine,
  Working,
} from "@/blocks/model";

type Body = Record<string, unknown>;

const NOTICE_KIND: Record<string, "refused" | "unavailable" | "limit"> = {
  refused: "refused",
  unavailable: "unavailable",
  limited: "limit",
};
const CHOICES_AFTER: Record<string, string> = {
  refused: "You could ask instead:",
  not_understood: "Did you mean:",
  unavailable: "You could ask instead:",
  limited: "You could ask instead:",
};

const isObj = (v: unknown): v is Body => typeof v === "object" && v !== null && !Array.isArray(v);
const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const str = (v: unknown): string => (v === null || v === undefined ? "" : String(v));
const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

function check(v: unknown): Check | null {
  if (!isObj(v) || typeof v.ok !== "boolean") return null;
  const c: Check = { ok: v.ok };
  if (typeof v.numbers_checked === "number") c.numbers_checked = v.numbers_checked;
  if (Array.isArray(v.unsupported)) c.unsupported = v.unsupported.map(str);
  return c;
}

function working(b: Body): Working {
  const queries: string[] = [];
  if (b.sql) queries.push(str(b.sql));
  if (isObj(b.compare) && b.compare.second_sql) queries.push(str(b.compare.second_sql));
  if (b.cypher) queries.push(str(b.cypher));
  const understood: UnderstoodLine[] = arr(b.understood)
    .filter(isObj)
    .map((u) => ({ words: str(u.words), meaning: str(u.meaning), detail: str(u.detail), source: str(u.source) }));
  return {
    type: "working",
    route: str(b.route) || "none",
    understood,
    assumptions: arr(b.assumptions).map(str),
    queries,
    tables: arr(b.tables).map(str),
    tool: isObj(b.tool) ? b.tool : null,
    check: check(b.check),
    data_as_of: typeof b.data_as_of === "string" ? b.data_as_of : null,
    model: typeof b.model === "string" ? b.model : null,
    cost_usd: num(b.cost_usd),
    latency_ms: num(b.latency_ms),
  };
}

function choices(options: unknown): Choice[] {
  return arr(options)
    .filter(isObj)
    .filter((o) => o.label)
    .map((o) => ({
      label: str(o.label),
      question: o.rephrase ? str(o.rephrase) : null,
      metric: o.metric ? str(o.metric) : null,
    }));
}

const hasWork = (w: Working) =>
  !!(w.understood?.length || w.assumptions?.length || w.queries?.length || w.tables?.length || w.tool || w.check);

/** One /api/ask answer body as blocks, without charts. */
export function compatState(body: unknown, thread: string | null = null): AnswerState {
  const b: Body = isObj(body) ? body : {};
  const status = str(b.status) || "error";
  const text = str(b.text);
  const w = working(b);
  const blocks: Block[] = [];
  if (status !== "answered") {
    const ch = choices(b.options);
    if (status === "clarify") {
      blocks.push({ type: "question", text, choices: ch });
    } else {
      blocks.push({ type: "notice", kind: NOTICE_KIND[status] ?? "error", text });
      if (ch.length) blocks.push({ type: "question", text: CHOICES_AFTER[status] ?? "You could ask instead:", choices: ch });
    }
    if (hasWork(w)) blocks.push(w);
  } else {
    blocks.push({ type: "summary", text, checked: w.check ? w.check.ok : null });
    const columns = arr(b.columns).map(str);
    const rows = arr(b.rows).filter(Array.isArray) as unknown[][];
    if (columns.length && rows.length) {
      blocks.push({ type: "table", columns, rows, truncated: b.rows_truncated === true });
    }
    const cites = arr(b.citations).filter(isObj).filter((c) => c.id);
    if (cites.length) {
      blocks.push({ type: "sources", items: cites.map((c) => ({ id: str(c.id), title: str(c.title) || str(c.id) })) });
    }
    blocks.push(w);
  }
  return { version: 1, status, question: str(b.question), thread, blocks };
}

/** /api/me/ask answers {thread, read_as, answer}; the answer is the same body as /api/ask. */
export function compatTurnState(body: unknown): { state: AnswerState; readAs: string | null } {
  const b: Body = isObj(body) ? body : {};
  const thread = typeof b.thread === "string" ? b.thread : null;
  return { state: compatState(b.answer, thread), readAs: typeof b.read_as === "string" && b.read_as ? b.read_as : null };
}
