// One "why did it change" investigation as the service streams it (ADR-0035), written by hand
// from blocks.py `blocks_from_answer` / `blocks_from_investigation` and service.py
// `StreamProgress`. Copied from a real local run of "Why did total sales fall in December
// 2013?" on Bedrock with round 1's minimum (16 Dec 2026, inv-20261216T005257Z-de344010, plan
// by the planner, 12 model calls): t1 is the standard splits code adds to every plan ("added
// by the playbook rule", no model call), t2 the planner's sales task (the analyst added other
// cuts and drilled into Reseller, a mover of t1's channel cut). Cut to fit: one finding per
// task, round 2 to its first task (the run had four), tables to their first rows. A share
// inside a part names its one basis ("79.5% of Reseller's fall"); the summary opens with the
// code-written headline. `partialRun` is the same run cut off by a time limit (one task
// failed, status partial, the code-written answer). No relative-path aliases: Playwright
// imports this.
import type { AnswerState, Block, Finding, Plan, PlanTask } from "../blocks/model";

export const Q_DEC = "Why did total sales fall in December 2013?";
const MODEL = "bedrock-converse/deepseek.v3.2";

const UNDERSTOOD = [
  "Total sales (USD): the governed metric total_sales",
  "'december 2013' read as 2013-12-01 to 2013-12-31 (a calendar month), compared with the month before it (2013-11-01 to 2013-11-30)",
];
/** The completeness notes in the product's own words (the answer's assumptions). */
const RAW_NOTES = [
  "reseller data ends on 2013-11-29, internet data on 2014-01-28; combined numbers stop at 2013-11-29",
  "2013-12-01 to 2013-12-31 runs past 2013-11-29: it has no reseller data after 2013-11-29",
];
/** The data notes the page shows: one plain line per gap, written by code (lines.gap_notes). */
const NOTES: [string, ...string[]] = [
  "December 2013 has no reseller data: reseller data ends on 29 November 2013 (31 of 31 days missing).",
  "November 2013 is missing its last day of reseller data (1 of 30 days); the comparison keeps the full month.",
];

type TaskState = PlanTask["status"];
const TASKS: Omit<PlanTask, "status" | "steps" | "ms">[] = [
  { id: "t1", agent: "sales", label: "Sales analyst", ask: "Where does the change sit across the standard splits?", round: 1, note: "added by the playbook rule (the standard splits, run by code: no model call)" },
  { id: "t2", agent: "sales", label: "Sales analyst", ask: "Where did the total sales change sit across channels, product categories, and sales territories?", round: 1, note: "" },
  { id: "t3", agent: "forecast", label: "Forecast check", ask: "Did December's actual sales fall inside the forecast's expected range?", round: 1, note: "" },
  { id: "t4", agent: "documents", label: "Documents", ask: "What promotions or data notes were recorded in November and December?", round: 1, note: "" },
  { id: "t5", agent: "sales", label: "Sales analyst", ask: "Where did the Reseller sales change sit by promotion type?", round: 2, note: "the playbook rule added the split by promotion type" },
];
const STEPS: Record<string, string[]> = {
  t1: ["by channel", "by product category", "by sales territory group"],
  t2: ["by product subcategory", "by sales territory country", "by product category, inside Reseller"],
  t3: ["get_forecast for the total series"],
  t4: ["9 promotions or data notes in the two periods"],
  t5: ["by promotion type, inside Reseller"],
};
const MS: Record<string, number> = { t1: 91, t2: 1536, t3: 109, t4: 2238, t5: 1016 };

export const findings: Record<string, Finding> = {
  channel: {
    type: "finding",
    task_id: "t1",
    agent: "sales",
    agent_label: "Sales analyst",
    title: "Total sales by channel",
    status: "ok",
    lines: ["Reseller: 3,416,235 to 0, change -3,416,235, 102.8% of the fall", "Internet: 1,780,920 to 1,874,360, change +93,440, moved the other way"],
    table: {
      type: "table",
      columns: ["channel", "November 2013", "December 2013", "change", "share of change (%)"],
      rows: [
        ["Reseller", 3416234.85, 0.0, -3416234.85, 102.8],
        ["Internet", 1780920.06, 1874360.29, 93440.23, -2.8],
      ],
      truncated: false,
    },
    sources: [],
    queries: ["SELECT FactSales.Channel, ROUND(SUM(FactSales.SalesAmount), 2) AS total_sales FROM FactSales WHERE FactSales.OrderDate BETWEEN '2013-11-01' AND '2013-11-30' GROUP BY 1"],
    checked: true,
    note: "",
  },
  forecast: {
    type: "finding",
    task_id: "t3",
    agent: "forecast",
    agent_label: "Forecast check",
    title: "Forecast against actual (total)",
    status: "ok",
    lines: ["The forecast for total units cannot be compared with the actual: reseller data stops inside November 2013."],
    table: null,
    sources: [],
    queries: ["get_forecast {\"series_id\": \"total\"}"],
    checked: null,
    note: "Forecasts are in units, not Total sales (USD), and the actual cannot be compared with the forecast: reseller data stops on 29 November 2013, inside the compared periods.",
  },
  documents: {
    type: "finding",
    task_id: "t4",
    agent: "documents",
    agent_label: "Documents",
    title: "Promotions and data notes",
    status: "ok",
    lines: ["Data note: Reseller data ends on 29 November 2013 [data_note:adventureworks:reseller-data-ends-on-29-november-2013]."],
    table: null,
    sources: [{ id: "data_note:adventureworks:reseller-data-ends-on-29-november-2013", title: "AdventureWorks data notes, Reseller data ends on 29 November 2013" }],
    queries: ["documents: total sales promotion data note 2013-11 2013-12"],
    checked: true,
    note: "8 more promotions or data notes in these periods were not cited.",
  },
  reseller: {
    type: "finding",
    task_id: "t2",
    agent: "sales",
    agent_label: "Sales analyst",
    title: "Total sales by product category, inside Reseller",
    status: "ok",
    lines: [
      "Inside Reseller: 3,416,235 to 0, change -3,416,235 (-100.0%)",
      "Bikes: 2,716,129 to 0, change -2,716,129, 79.5% of Reseller's fall",
      "Components: 577,852 to 0, change -577,852, 16.9% of Reseller's fall",
      "Clothing: 83,642 to 0, change -83,642, 2.4% of Reseller's fall",
    ],
    table: {
      type: "table",
      columns: ["product category", "November 2013", "December 2013", "change", "share of change (%)"],
      rows: [
        ["Bikes", 2716128.86, 0.0, -2716128.86, 79.5],
        ["Components", 577852.35, 0.0, -577852.35, 16.9],
        ["Clothing", 83642.49, 0.0, -83642.49, 2.4],
      ],
      truncated: false,
    },
    sources: [],
    queries: ["SELECT DimProductCategory.EnglishProductCategoryName, ROUND(SUM(FactSales.SalesAmount), 2) FROM FactSales ... WHERE FactSales.Channel = 'Reseller' ..."],
    checked: true,
    note: "",
  },
  promotion: {
    type: "finding",
    task_id: "t5",
    agent: "sales",
    agent_label: "Sales analyst",
    title: "Total sales by promotion type, inside Reseller",
    status: "ok",
    lines: [
      "Inside Reseller: 3,416,235 to 0, change -3,416,235 (-100.0%)",
      "No Discount: 3,281,603 to 0, change -3,281,603, 96.1% of Reseller's fall",
      "Volume Discount: 122,496 to 0, change -122,496, 3.6% of Reseller's fall",
      "Discontinued Product: 12,136 to 0, change -12,136, 0.4% of Reseller's fall",
    ],
    table: {
      type: "table",
      columns: ["promotion type", "November 2013", "December 2013", "change", "share of change (%)"],
      rows: [
        ["No Discount", 3281602.99, 0.0, -3281602.99, 96.1],
        ["Volume Discount", 122495.88, 0.0, -122495.88, 3.6],
        ["Discontinued Product", 12135.99, 0.0, -12135.99, 0.4],
      ],
      truncated: false,
    },
    sources: [],
    queries: ["SELECT DimPromotion.EnglishPromotionType, ROUND(SUM(FactSales.SalesAmount), 2) FROM FactSales ... WHERE FactSales.Channel = 'Reseller' ..."],
    checked: true,
    note: "",
  },
};

export function plan(states: Partial<Record<string, TaskState>>, over: Partial<Plan> = {}): Plan {
  return {
    type: "plan",
    status: "running",
    plan_by: "planner",
    understood: UNDERSTOOD,
    tasks: TASKS.filter((t) => states[t.id]).map((t) => {
      const st = states[t.id]!;
      const ms = st === "done" ? MS[t.id]! : st === "failed" ? 15000 : null;
      return { ...t, status: st, steps: st === "running" || st === "done" ? STEPS[t.id]! : [], ms, note: st === "failed" ? "did not finish within 15 s" : t.note };
    }),
    model_calls: 2,
    cost_usd: 0.0009,
    ms: 900,
    ...over,
  };
}

export function working(p: Plan, found: Finding[]): AnswerState {
  return { version: 1, status: "working", question: Q_DEC, thread: null, blocks: [p, ...found] };
}

const SUMMARY =
  "Data gap: December 2013 has no reseller data: reseller data ends on 29 November 2013 (31 of 31 days missing). The periods are not like for like. Like for like (Internet only, the sources complete in both periods): 1,780,920 in November 2013 to 1,874,360 in December 2013, change +93,440 (+5.2%). Total sales fell from 5,197,155 in November 2013 to 1,874,360 in December 2013 (-3,322,795, -63.9%). Reseller accounts for 102.8% of the fall, while Internet moved the other way. Bikes account for 79.0% of the fall, Components 17.4%, Clothing 2.4%. Inside Reseller, No Discount accounts for 96.1% of Reseller's fall, Volume Discount 3.6%, Discontinued Product 0.4%.";
/** The code-written answer of the partial run: the lead, the headline, the first "By" line. */
const CODE_SUMMARY =
  "Data gap: December 2013 has no reseller data: reseller data ends on 29 November 2013 (31 of 31 days missing). The periods are not like for like. Like for like (Internet only, the sources complete in both periods): 1,780,920 in November 2013 to 1,874,360 in December 2013, change +93,440 (+5.2%). Total sales fell from 5,197,155 in November 2013 to 1,874,360 in December 2013 (-3,322,795, -63.9%). By channel: Reseller -3,416,235 (102.8% of the fall); Internet +93,440 (moved the other way).";

function workingBlock(found: Finding[], check: { ok: boolean; used: boolean }): Block {
  return {
    type: "working",
    route: "investigate",
    understood: [],
    assumptions: [...UNDERSTOOD, ...RAW_NOTES],
    queries: found.flatMap((f) => f.queries ?? []),
    tables: [],
    tool: null,
    check: { ok: check.ok, numbers_checked: 8, unsupported: check.ok ? [] : ["9"], used: check.used },
    data_as_of: "2013-11-29",
    model: MODEL,
    cost_usd: 0.00848,
    latency_ms: 11350,
  };
}

const ALL_DONE = { t1: "done", t2: "done", t3: "done", t4: "done", t5: "done" } as const;
const FOUND = [findings.channel!, findings.reseller!, findings.forecast!, findings.documents!, findings.promotion!];

/** The final checked answer: summary, data notes, plan, findings, working. */
export const investigationAnswer: AnswerState = {
  version: 1,
  status: "answered",
  question: Q_DEC,
  thread: null,
  blocks: [
    { type: "summary", text: SUMMARY, checked: true, written_by: "model", model_text_rejected: false },
    { type: "data_notes", items: NOTES, basis: "Written by code from the data's own dates" },
    plan(ALL_DONE, { status: "done", model_calls: 12, cost_usd: 0.00848, ms: 11350 }),
    ...FOUND,
    workingBlock(FOUND, { ok: true, used: true }),
  ],
};

const ids = { threadId: "t-1", runId: "r-1" };
type Ev = Record<string, unknown> & { type: string };
const sub = (t: string) => `r-1:${t}`;
const step = (name: string, agent?: string): Ev[] => {
  const tag = agent ? { subagentRunId: sub(agent) } : {};
  return [
    { type: "STEP_STARTED", stepName: name, ...tag },
    { type: "STEP_FINISHED", stepName: name, ...tag },
  ];
};
const snap = (s: AnswerState): Ev => ({ type: "STATE_SNAPSHOT", snapshot: s });
const started = (t: string, name: string, label: string): Ev => ({ type: "SUBAGENT_STARTED", subagentRunId: sub(t), name, description: label });

/** The whole stream of one investigation, in the order the service sends it: the plan, four
 *  agents at once (the standard splits, SQL only, end first; the others' steps interleaved),
 *  findings one by one, a follow-up round, the answer. */
export function investigationEvents(final: AnswerState = investigationAnswer): Ev[] {
  const q4 = { t1: "queued", t2: "queued", t3: "queued", t4: "queued" } as const;
  return [
    { type: "RUN_STARTED", ...ids },
    ...step("understand"),
    ...step("measure"),
    ...step("plan"),
    snap(working(plan(q4), [])),
    started("t1", "sales", "Sales analyst"),
    started("t2", "sales", "Sales analyst"),
    started("t3", "forecast", "Forecast check"),
    started("t4", "documents", "Documents"),
    snap(working(plan({ t1: "running", t2: "running", t3: "running", t4: "running" }), [])),
    ...step("run_cut", "t1"),
    ...step("run_cut", "t1"),
    ...step("run_cut", "t1"),
    { type: "SUBAGENT_FINISHED", subagentRunId: sub("t1") },
    snap(working(plan({ t1: "done", t2: "running", t3: "running", t4: "running" }), [findings.channel!])),
    { type: "STEP_STARTED", stepName: "pick_cuts", subagentRunId: sub("t2") },
    { type: "STEP_STARTED", stepName: "call_tool", subagentRunId: sub("t3") },
    { type: "STEP_STARTED", stepName: "retrieve", subagentRunId: sub("t4") },
    { type: "STEP_FINISHED", stepName: "call_tool", subagentRunId: sub("t3") },
    { type: "SUBAGENT_FINISHED", subagentRunId: sub("t3") },
    snap(working(plan({ t1: "done", t2: "running", t3: "done", t4: "running" }), [findings.channel!, findings.forecast!])),
    { type: "STEP_FINISHED", stepName: "pick_cuts", subagentRunId: sub("t2") },
    ...step("run_cut", "t2"),
    ...step("run_cut", "t2"),
    ...step("pick_drills", "t2"),
    ...step("run_cut", "t2"),
    { type: "SUBAGENT_FINISHED", subagentRunId: sub("t2") },
    snap(working(plan({ t1: "done", t2: "done", t3: "done", t4: "running" }), [findings.channel!, findings.reseller!, findings.forecast!])),
    { type: "STEP_FINISHED", stepName: "retrieve", subagentRunId: sub("t4") },
    { type: "SUBAGENT_FINISHED", subagentRunId: sub("t4") },
    snap(working(plan({ t1: "done", t2: "done", t3: "done", t4: "done" }), [findings.channel!, findings.reseller!, findings.forecast!, findings.documents!])),
    ...step("follow_up"),
    started("t5", "sales", "Sales analyst"),
    ...step("run_cut", "t5"),
    { type: "SUBAGENT_FINISHED", subagentRunId: sub("t5") },
    snap(working(plan(ALL_DONE, { status: "writing" }), FOUND)),
    ...step("write_answer"),
    ...step("check"),
    snap(final),
    { type: "RUN_FINISHED", ...ids },
  ];
}

/** The same run cut off: the documents agent passed its time limit, so the answer is partial
 *  and written by code (the model's summary did not pass), with what did not finish named. */
const PARTIAL_FOUND = [findings.channel!, findings.reseller!, findings.forecast!];
export const partialAnswer: AnswerState = {
  version: 1,
  status: "answered",
  question: Q_DEC,
  thread: null,
  blocks: [
    { type: "summary", text: CODE_SUMMARY, checked: null, written_by: "code", model_text_rejected: true },
    { type: "data_notes", items: NOTES, basis: "Written by code from the data's own dates" },
    plan(
      { t1: "done", t2: "done", t3: "done", t4: "failed" },
      { status: "partial", plan_by: "standard", model_calls: 6, cost_usd: 0.0041, ms: 15880 },
    ),
    ...PARTIAL_FOUND,
    {
      type: "finding",
      task_id: "t4",
      agent: "documents",
      agent_label: "Documents",
      title: "Promotions and data notes",
      status: "failed",
      lines: [],
      table: null,
      sources: [],
      queries: [],
      checked: null,
      note: "did not finish within 15 s",
    },
    { type: "notice", kind: "limit", text: "Not finished, so not in the answer: Documents (t4): did not finish within 15 s." },
    workingBlock(PARTIAL_FOUND, { ok: false, used: false }),
  ],
};

export function partialEvents(): Ev[] {
  const q4 = { t1: "queued", t2: "queued", t3: "queued", t4: "queued" } as const;
  const standard = { plan_by: "standard" as const };
  return [
    { type: "RUN_STARTED", ...ids },
    ...step("understand"),
    ...step("measure"),
    ...step("plan"),
    snap(working(plan(q4, standard), [])),
    started("t1", "sales", "Sales analyst"),
    started("t2", "sales", "Sales analyst"),
    started("t3", "forecast", "Forecast check"),
    started("t4", "documents", "Documents"),
    { type: "STEP_STARTED", stepName: "retrieve", subagentRunId: sub("t4") },
    ...step("run_cut", "t1"),
    ...step("run_cut", "t1"),
    ...step("run_cut", "t1"),
    { type: "SUBAGENT_FINISHED", subagentRunId: sub("t1") },
    ...step("pick_cuts", "t2"),
    ...step("run_cut", "t2"),
    ...step("run_cut", "t2"),
    ...step("pick_drills", "t2"),
    ...step("run_cut", "t2"),
    { type: "SUBAGENT_FINISHED", subagentRunId: sub("t2") },
    ...step("call_tool", "t3"),
    { type: "SUBAGENT_FINISHED", subagentRunId: sub("t3") },
    snap(working(plan({ t1: "done", t2: "done", t3: "done", t4: "running" }, standard), PARTIAL_FOUND)),
    { type: "STEP_FINISHED", stepName: "retrieve", subagentRunId: sub("t4") },
    { type: "SUBAGENT_ERROR", subagentRunId: sub("t4"), message: "Documents did not finish.", code: "task_failed" },
    ...step("write_answer"),
    ...step("check"),
    snap(partialAnswer),
    { type: "RUN_FINISHED", ...ids },
  ];
}
