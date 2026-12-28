// The run board's model: every state on the Investigate page's board, derived from the live
// AG-UI run (run.ts) and nothing else. No state is guessed: where the stream does not say,
// the board shows less. Signals used:
//   * the run's own steps (no `agent`): understand (the gate reads the question), measure,
//     plan, follow_up, write_answer, check (the writer's summary and its check);
//   * sub-agents (SUBAGENT_STARTED / FINISHED / ERROR), one per task, id "<run>:<task>[:n]";
//   * the "working" snapshots and the final answer: the plan block (tasks, rounds, statuses,
//     plan_by, model_calls, cost_usd, ms) and the finding blocks (checked or not);
//   * the final answer's status (answered, clarify, refused, not_understood, limited, ...).
import type { BoardNode } from "@agentic/console-kit/run-node";
import type { RunSnapshot, Step, SubAgent } from "@/agui/run";
import type { InvestigateCaps } from "@/api/views";
import type { Finding, Plan, PlanTask, Summary } from "@/blocks/model";
import { stepLabel } from "@/blocks/labels";

export const AGENTS = ["sales", "forecast", "documents", "relationships"] as const;
export type AgentName = (typeof AGENTS)[number];


export type CardState = "queued" | "running" | "done" | "failed" | "skipped";
export type Card = {
  id: string;
  agent: AgentName;
  round: 1 | 2;
  ask: string;
  state: CardState;
  /** the step it is on now (a stage label, or its own last choice), while it works */
  step: string | null;
  /** the service's own duration for the task */
  ms: number | null;
  playbook: boolean;
  note: string;
  finding: { title: string; checked: boolean | null; status: string; more: number } | null;
  /** first start and last end as this page received them (performance.now(), ms) */
  t0: number | null;
  t1: number | null;
};

export type ColumnState = "idle" | "queued" | "active" | "done" | "failed" | "unused";
export type Column = { agent: AgentName; state: ColumnState; cards: Card[] };

export type Band = { name: "Planning" | "Planning round 2" | "Writing and checking"; t0: number; t1: number | null };

export type Meter = { value: number | null; cap: number | null; hit: boolean };

export type BoardModel = {
  /** idle: no run yet; live: an investigation or a gate decision under way; done; stopped */
  phase: "idle" | "running" | "done";
  investigated: boolean;
  ok: boolean;
  partial: boolean;
  gate: BoardNode;
  measure: BoardNode;
  planner: BoardNode;
  checker: BoardNode;
  writer: BoardNode;
  record: BoardNode;
  columns: Record<AgentName, Column>;
  rounds: (1 | 2)[];
  cards: Card[];
  bands: Band[];
  meters: { calls: Meter; usd: Meter; time: Meter };
  /** one short line per stage, for the polite live region */
  stage: string;
};

export const IDLE_TEXT = {
  gate: "Is this a 'why did it change' question on one known metric?",
  measure: "Both totals, the change, data completeness",
  planner: "Code measures every split; the planner is asked when no part stands out",
  checker: "Checks every finding against its own rows",
  writer: "A short summary. Every number, every name and every cause word is checked.",
  record: "The plan, tasks, queries, checks, cost and time are stored.",
};

/** Where the gate sent a question that was not investigated, by the answer's status. */
const GATE_END: Record<string, string> = {
  clarify: "It asked a question back",
  refused: "Refused at the gate",
  not_understood: "Not understood",
  limited: "Stopped by today's limit",
  unavailable: "The service is not available",
  error: "Stopped by an error",
};
const OWN_GATE_STEPS = new Set(["understand", "measure", "plan"]);
const TASK_ID = /:([^:]+)(?::\d+)?$/;

/** The task id a sub-agent run belongs to ("<run>:t2" or "<run>:t2:2" for a retry). */
export function taskOf(subId: string): string | null {
  return TASK_ID.exec(subId)?.[1] ?? null;
}

/** Who planned, in two or three words: code first (with or without the planner after it), the
 *  planner, or the standard plan code falls back to. */
function planMaker(plan: Plan | null): string {
  if (plan?.plan_note) return plan.plan_by === "planner" ? "code, then planner" : "planned by code";
  return plan?.plan_by === "standard" ? "standard plan" : "planner";
}

/** The newest plan block of a run: its tasks, and whether it was cut off (`partial`). */
export const lastPlan = (s: RunSnapshot["state"]): Plan | null => {
  const blocks = s?.blocks ?? [];
  for (let i = blocks.length - 1; i >= 0; i--) if (blocks[i]?.type === "plan") return blocks[i] as Plan;
  return null;
};

function cardOf(t: PlanTask, subs: SubAgent[], steps: Step[], findings: Finding[]): Card {
  const latest = subs[subs.length - 1];
  const planned = t.status ?? "queued";
  const state: CardState =
    planned === "skipped" ? "skipped" : latest ? (latest.status === "running" ? "running" : latest.status === "failed" ? "failed" : "done") : planned;
  let step: string | null = null;
  if (state === "running") {
    const open = latest ? steps.filter((s) => s.agent === latest.id && s.status === "running") : [];
    const cur = open[open.length - 1];
    step = cur ? stepLabel(cur.name) : (t.steps?.[t.steps.length - 1] ?? null);
  }
  const mine = findings.filter((f) => f.task_id === t.id);
  const f = mine[0];
  const starts = subs.map((s) => s.t0).filter((x): x is number => typeof x === "number");
  const ends = subs.map((s) => s.t1).filter((x): x is number => typeof x === "number");
  return {
    id: t.id,
    agent: t.agent,
    round: t.round === 2 ? 2 : 1,
    ask: t.ask,
    state,
    step,
    ms: typeof t.ms === "number" ? t.ms : null,
    playbook: /playbook rule/i.test(t.note ?? ""),
    // the wire joins "who added it" and "why it failed" with "; ": the card shows the first as its own line
    note: (t.note ?? "").split("; ").filter((x) => !/playbook rule/i.test(x)).join("; "),
    finding: f
      ? { title: f.title || f.lines?.[0] || "", checked: f.checked ?? null, status: f.status ?? "ok", more: mine.length - 1 }
      : null,
    t0: starts.length ? Math.min(...starts) : null,
    t1: state === "running" || !ends.length ? null : Math.max(...ends),
  };
}

function columnState(cards: Card[], unused: boolean): ColumnState {
  if (!cards.length) return unused ? "unused" : "idle";
  if (cards.some((c) => c.state === "running")) return "active";
  if (cards.some((c) => c.state === "failed")) return "failed";
  if (cards.some((c) => c.state === "queued")) return "queued";
  return "done";
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** The checker's line, counting only findings where a check applies. A Relationships finding is
 *  names only (`checked` null): nothing to check, said as such. Another finding with nothing to
 *  check (a forecast that could not be compared) is said as such too. Never "k of n", which
 *  reads as a failure when nothing failed. */
export function checkerText(findings: Finding[]): string {
  const passed = findings.filter((f) => f.checked === true).length;
  const couldNot = findings.filter((f) => f.checked === false || (f.status === "unchecked" && f.checked !== true)).length;
  const open = findings.filter((f) => (f.checked === null || f.checked === undefined) && (f.status ?? "ok") === "ok");
  const names = open.filter((f) => f.agent === "relationships").length;
  const nothing = open.length - names;
  const head = couldNot
    ? `${passed} checked · ${couldNot} could not be checked`
    : `${plural(passed, "finding", "findings")} checked against ${passed === 1 ? "its" : "their"} rows`;
  return [head, names ? `${names} ${names === 1 ? "lists" : "list"} names only` : "", nothing ? `${nothing} with nothing to check` : ""].filter(Boolean).join(" · ");
}

export function boardModel(
  run: Pick<RunSnapshot, "steps" | "agents" | "state" | "status" | "error" | "startedAt" | "endedAt">,
  caps: InvestigateCaps | null,
  clock: number | null = null,
): BoardModel {
  const own = run.steps.filter((s) => !s.agent);
  const has = (n: string) => own.some((s) => s.name === n);
  const open = (n: string) => own.some((s) => s.name === n && s.status === "running");
  const state = run.state;
  const final = state && state.status !== "working" ? state : null;
  const plan = lastPlan(state);
  const findings = (state?.blocks ?? []).filter((b): b is Finding => b?.type === "finding");
  const running = run.status === "running";
  const ended = run.status === "done" || run.status === "error";
  const investigated = plan !== null || has("plan");
  const ok = !!final && final.status === "answered" && plan !== null;
  const partial = ok && plan!.status === "partial";
  // a run that ended without the investigation's answer: whatever was active stopped there
  const halt = ended && !ok;
  const live = (active: boolean, text: string, done: BoardNode): BoardNode =>
    active ? (halt ? { state: "stopped", text: "Stopped here" } : { state: "active", text }) : done;

  // --- gate and measure -------------------------------------------------------------------
  const gateNo = own.find((s) => !OWN_GATE_STEPS.has(s.name)) && !has("measure") && !investigated;
  let gate: BoardNode = { state: "idle", text: IDLE_TEXT.gate };
  if (run.status !== "idle") {
    if (has("measure") || investigated) gate = { state: "done", text: "Yes: one metric, two periods" };
    else if (final) gate = { state: "stopped", text: GATE_END[final.status] ?? "Answered by the ordinary chat route" };
    else if (gateNo) gate = { state: "stopped", text: "Not a 'why' question: the ordinary chat route answers" };
    else if (run.status === "error") gate = run.steps.length || state ? { state: "stopped", text: "Stopped by an error" } : gate;
    else gate = { state: "active", text: "Reading the question" };
  }
  let measure: BoardNode = { state: "idle", text: IDLE_TEXT.measure };
  if (has("measure")) {
    if (open("measure")) measure = live(true, "Measuring both periods", measure);
    else if (final && !investigated) measure = { state: "stopped", text: final.status === "refused" ? "Refused: nothing to compare" : GATE_END[final.status] ?? "Stopped here" };
    else if (!investigated && halt) measure = { state: "stopped", text: "Stopped here" };
    else measure = { state: "done", text: "Both periods measured" };
  }

  // --- planner ------------------------------------------------------------------------------
  const tasks = plan?.tasks ?? [];
  const r1 = tasks.filter((t) => (t.round ?? 1) === 1).length;
  const r2 = tasks.filter((t) => t.round === 2).length;
  let planner: BoardNode = { state: "idle", text: IDLE_TEXT.planner };
  if (investigated) {
    const choosing = open("follow_up");
    const making = open("plan") || !tasks.length;
    const planned = `${plural(r1, "task", "tasks")} · ${planMaker(plan)}${r2 ? ` · ${plural(r2, "follow-up", "follow-ups")}` : ""}`;
    planner = live(choosing || making, choosing ? "Choosing follow-ups after reading the findings" : "Making the plan", tasks.length ? { state: "done", text: planned } : { state: "idle", text: IDLE_TEXT.planner });
  }

  // --- the four agents ----------------------------------------------------------------------
  const cards = tasks.map((t) => cardOf(t, run.agents.filter((a) => taskOf(a.id) === t.id), run.steps, findings));
  const columns = Object.fromEntries(
    AGENTS.map((a) => {
      const mine = cards.filter((c) => c.agent === a);
      return [a, { agent: a, state: columnState(mine, ok), cards: mine }];
    }),
  ) as Record<AgentName, Column>;
  const rounds: (1 | 2)[] = !cards.length ? [] : cards.some((c) => c.round === 2) ? [1, 2] : [1];

  // --- exit rail ------------------------------------------------------------------------------
  const checkText = findings.length ? checkerText(findings) : "Waiting for the first finding";
  const anyEnded = run.agents.some((a) => a.status !== "running") || findings.length > 0;
  let checker: BoardNode = { state: "idle", text: IDLE_TEXT.checker };
  if (ok) checker = { state: "done", text: checkText };
  else if (investigated && anyEnded) checker = live(true, checkText, checker);

  const planAt = own.findIndex((s) => s.name === "plan");
  const after = planAt >= 0 ? own.slice(planAt + 1) : [];
  const writing = plan?.status === "writing" || after.some((s) => s.name === "write_answer");
  const summary = final?.blocks.find((b): b is Summary => b?.type === "summary");
  let writer: BoardNode = { state: "idle", text: IDLE_TEXT.writer };
  if (ok) {
    writer = {
      state: "done",
      text: summary?.model_text_rejected
        ? "The model's summary did not pass; code wrote it from the rows"
        : summary?.written_by === "code"
          ? "Code wrote the summary from the rows"
          : "Summary written; its numbers passed the check",
    };
  } else if (investigated && writing) {
    const checking = after.some((s) => s.name === "check" && s.status === "running");
    writer = live(true, checking ? "Checking the summary" : "Writing the summary", writer);
  }
  const record: BoardNode = ok ? { state: "done", text: partial ? "Run closed: partly done" : "Run closed: done" } : { state: "idle", text: IDLE_TEXT.record };

  // --- bands (the run's own timed stages, as this page received them) -----------------------
  // the writer's write_answer and check steps (a repair repeats them) make ONE band
  const bands: Band[] = [];
  for (const s of own) {
    if (typeof s.t0 !== "number") continue;
    const t1 = typeof s.t1 === "number" ? s.t1 : null;
    if (s.name === "plan") bands.push({ name: "Planning", t0: s.t0, t1 });
    else if (s.name === "follow_up") bands.push({ name: "Planning round 2", t0: s.t0, t1 });
    else if ((s.name === "write_answer" || s.name === "check") && planAt >= 0 && own.indexOf(s) > planAt) {
      const last = bands[bands.length - 1];
      if (last?.name === "Writing and checking") last.t1 = t1;
      else bands.push({ name: "Writing and checking", t0: s.t0, t1 });
    }
  }

  // --- limits ---------------------------------------------------------------------------------
  const calls = investigated && plan ? (plan.model_calls ?? 0) : null;
  const usd = investigated && plan ? (plan.cost_usd ?? 0) : null;
  const pageMs = running && run.startedAt !== null && clock !== null ? Math.max(0, clock - run.startedAt) : null;
  const ms = !investigated ? null : running ? pageMs : (plan?.ms ?? null);
  const meters = {
    calls: { value: calls, cap: caps?.modelCalls ?? null, hit: partial && caps !== null && calls !== null && calls >= caps.modelCalls },
    usd: { value: usd, cap: caps?.usd ?? null, hit: partial && caps !== null && usd !== null && usd >= caps.usd },
    time: { value: ms, cap: caps ? caps.hardStopSeconds * 1000 : null, hit: partial && caps !== null && ms !== null && ms >= caps.hardStopSeconds * 1000 },
  };

  // --- one line per stage for screen readers ---------------------------------------------------
  let stage = "";
  if (run.status !== "idle") {
    if (ok) stage = partial ? "Investigation stopped at a limit. The answer names what did not finish." : "Investigation done. The answer is below.";
    else if (gate.state === "stopped") stage = gate.text;
    else if (halt) stage = "The run stopped.";
    else if (writer.state === "active") stage = "Writing the answer.";
    else if (AGENTS.some((a) => columns[a].state === "active")) stage = "Agents at work.";
    else if (planner.state === "active") stage = "Planning.";
    else if (measure.state === "active") stage = "Measuring both periods.";
    else stage = "Reading the question.";
  }

  return {
    phase: run.status === "idle" ? "idle" : running ? "running" : "done",
    investigated,
    ok,
    partial,
    gate,
    measure,
    planner,
    checker,
    writer,
    record,
    columns,
    rounds,
    cards,
    bands,
    meters,
    stage,
  };
}

/** "2.4 s" from milliseconds; a task under 0.05 s says so rather than "0.0 s". */
export const seconds = (ms: number) => (ms > 0 && ms < 50 ? "under 0.1 s" : `${(ms / 1000).toFixed(1)} s`);

/** "N tasks: X s of agent work in Y s on the clock." X: the service's task durations summed;
 *  Y: first task start to last task end as this page received them. Null unless Y < X, and
 *  null when Y is shorter than the longest single task: then the events reached the page in a
 *  burst (a buffering proxy, a replay), and the page's clock says nothing about the run. */
export function parallelSentence(cards: Card[]): string | null {
  const timed = cards.filter((c) => c.ms !== null && c.t0 !== null && c.t1 !== null);
  if (timed.length < 2 || timed.length !== cards.filter((c) => c.state !== "skipped").length) return null;
  const work = timed.reduce((n, c) => n + (c.ms ?? 0), 0);
  const clock = Math.max(...timed.map((c) => c.t1!)) - Math.min(...timed.map((c) => c.t0!));
  if (!(clock < work) || clock < Math.max(...timed.map((c) => c.ms ?? 0))) return null;
  return `${timed.length} tasks: ${seconds(work)} of agent work in ${seconds(clock)} on the clock.`;
}
