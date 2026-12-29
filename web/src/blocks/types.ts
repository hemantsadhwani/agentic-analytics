/* GENERATED from blocks.schema.json (python -m agentic_reporting.agents.sales_chat.blocks --schema) by
 * scripts/gen-blocks.mjs. Do not edit: change agentic_reporting/agents/sales_chat/blocks.py, then `npm run gen`. */

export type Checked = boolean | null;
export type ModelTextRejected = boolean;
export type Text = string;
export type Type = "summary";
export type WrittenBy = ("model" | "code" | "quote") | null;
export type Basis = string;
/**
 * @minItems 1
 * @maxItems 4
 */
export type Items = [Kpi] | [Kpi, Kpi] | [Kpi, Kpi, Kpi] | [Kpi, Kpi, Kpi, Kpi];
export type ChangePct = number | null;
export type Label = string;
export type Note = string | null;
export type Value = number | string;
export type Measure = string | null;
export type Type1 = "kpis";
export type Change = number | null;
export type ChangePct1 = number | null;
export type Earlier = number | null;
export type Label1 = string;
export type Measure1 = string | null;
export type Note1 = string | null;
export type Type2 = "tile";
export type Value1 = number | string;
export type Category = string;
export type ChangePct2 = (number | null)[] | null;
export type Labels = string[];
export type Measure2 = string | null;
export type More = number;
/**
 * @minItems 1
 * @maxItems 6
 */
export type Series =
  | [Series1]
  | [Series1, Series1]
  | [Series1, Series1, Series1]
  | [Series1, Series1, Series1, Series1]
  | [Series1, Series1, Series1, Series1, Series1]
  | [Series1, Series1, Series1, Series1, Series1, Series1];
export type Name = string;
export type Values = (number | null)[];
export type Title = string;
export type Type3 = "bars";
export type DataTo = string | null;
export type Measure3 = string | null;
export type PartialPeriods = string[];
/**
 * @minItems 1
 */
export type Series2 = [Series1, ...Series1[]];
export type Title1 = string;
export type Type4 = "line";
export type X = string[];
export type XLabel = string;
export type Actual = (number | null)[] | null;
export type High = (number | null)[];
export type Interval = string | null;
export type Low = (number | null)[];
export type Measure4 = string | null;
export type Title2 = string;
export type Type5 = "band";
export type Value2 = (number | null)[];
export type X1 = string[];
export type XLabel1 = string;
export type Basis1 = string;
export type Labels1 = string[];
export type Measure5 = string | null;
export type Pct = number[];
export type Title3 = string;
export type Total = number;
export type Type6 = "share";
export type Values1 = number[];
export type GroupLabel = string | null;
/**
 * @minItems 1
 */
export type Groups = [NameGroup, ...NameGroup[]];
export type Items1 = string[];
export type Label2 = string | null;
export type ItemLabel = string;
export type Title4 = string;
export type Type7 = "names";
export type Columns = string[];
export type Rows = unknown[][];
export type Truncated = boolean;
export type Type8 = "table";
export type Id = string;
export type Title5 = string;
export type Items2 = Source[];
export type Type9 = "sources";
export type Assumptions = string[];
export type NumbersChecked = number;
export type Ok = boolean;
export type Unsupported = string[];
export type Used = boolean | null;
export type CostUsd = number | null;
export type DataAsOf = string | null;
export type LatencyMs = number | null;
export type Model = string | null;
export type Queries = string[];
export type Route = string;
export type Tables = string[];
export type Tool = {
  [k: string]: unknown | undefined;
} | null;
export type Type10 = "working";
export type Detail = string;
export type Meaning = string;
export type Source1 = string;
export type Words = string;
export type Understood = UnderstoodLine[];
export type Label3 = string;
export type Metric = string | null;
export type Question1 = string | null;
export type Choices = Choice[];
export type Text1 = string;
export type Type11 = "question";
export type Kind = "refused" | "unavailable" | "limit" | "error";
export type Text2 = string;
export type Type12 = "notice";
export type Basis2 = string;
/**
 * @minItems 1
 */
export type Items3 = [string, ...string[]];
export type Type13 = "data_notes";
export type CostUsd1 = number;
export type ModelCalls = number;
export type Ms = number;
export type PlanBy = "planner" | "standard";
export type PlanNote = string;
export type Status = "planning" | "running" | "writing" | "done" | "partial";
export type Agent = "sales" | "forecast" | "documents" | "relationships";
export type Ask = string;
export type Id1 = string;
export type Label4 = string;
export type Ms1 = number | null;
export type Note2 = string;
export type Round = 1 | 2;
export type Status1 = "queued" | "running" | "done" | "failed" | "skipped";
export type Steps = string[];
export type Tasks = PlanTask[];
export type Type14 = "plan";
export type Understood1 = string[];
export type Agent1 = "sales" | "forecast" | "documents" | "relationships";
export type AgentLabel = string;
export type Checked1 = boolean | null;
export type Lines = string[];
export type Note3 = string;
export type Queries1 = string[];
/**
 * @minItems 1
 * @maxItems 3
 */
export type Periods = [string] | [string, string] | [string, string, string];
export type SeriesId = string;
export type Sources1 = Source[];
export type Status2 = "ok" | "nothing" | "failed" | "unchecked";
export type TaskId = string;
export type Title6 = string;
export type Type15 = "finding";
export type CostUsd2 = number;
export type ModelCalls1 = number;
export type CostUsd3 = number | null;
export type Depth = number;
export type Detail1 = string | null;
export type Error = string | null;
export type Kind1 = "agent" | "tool" | "model" | "guardrail" | "step";
export type Model1 = string | null;
export type Ms2 = number;
export type Name1 = string;
export type StartMs = number;
export type TokensIn = number | null;
export type TokensOut = number | null;
export type Spans = TraceSpan[];
export type TokensIn1 = number;
export type TokensOut1 = number;
export type TotalMs = number;
export type TraceId = string;
export type Truncated1 = number;
export type Type16 = "trace";
export type Blocks = (
  | Summary
  | Kpis
  | Tile
  | Bars
  | Line
  | Band
  | Share
  | Names
  | Table
  | Sources
  | Working
  | Question
  | Notice
  | DataNotes
  | Plan
  | Finding
  | Trace
)[];
export type Question2 = string;
export type Status3 = string;
export type Thread = string | null;
export type Version = 1;

/**
 * The state the AG-UI stream carries once the answer is checked (``STATE_SNAPSHOT``).
 */
export interface AnswerState {
  blocks: Blocks;
  question: Question2;
  status: Status3;
  thread?: Thread;
  version?: Version;
}
/**
 * The answer in words, who wrote them, and the check on exactly these words (8 Dec 2026).
 *
 * * ``written_by``: ``model`` (the model's sentence, which passed the checks), ``code`` (a
 *   template over the rows: one row, a forecast over several months, or the fallback after
 *   the model's sentence failed), ``quote`` (a document passage quoted as written, after the
 *   model's answer failed). None: the answer does not say (an older body).
 * * ``checked``: the number checker's verdict on ``text``, the words shown, and nothing else.
 *   True only for a model sentence that passed. None when code wrote or quoted the words (the
 *   checker did not read them; template numbers are copied from the rows) and when the route
 *   has no check. False only for an older body that says nothing of who wrote the words and
 *   whose shown text failed; this service never shows a failed sentence.
 * * ``model_text_rejected``: the model wrote a sentence, it failed the number check or the
 *   hedge rule after its repair, and code or a quote replaced it. That failed verdict is in
 *   ``Working.check``, about the sentence that was not used.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Summary".
 */
export interface Summary {
  checked?: Checked;
  model_text_rejected?: ModelTextRejected;
  text: Text;
  type: Type;
  written_by?: WrittenBy;
}
/**
 * The headline figures above a chart: total, top item, its share, latest period and its
 * change. Code's arithmetic on the returned rows (see the module docstring).
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Kpis".
 */
export interface Kpis {
  basis?: Basis;
  items: Items;
  measure?: Measure;
  type: Type1;
}
/**
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Kpi".
 */
export interface Kpi {
  change_pct?: ChangePct;
  label: Label;
  note?: Note;
  value: Value;
}
/**
 * One number, and its change against the earlier period when the question compared.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Tile".
 */
export interface Tile {
  change?: Change;
  change_pct?: ChangePct1;
  earlier?: Earlier;
  label: Label1;
  measure?: Measure1;
  note?: Note1;
  type: Type2;
  value: Value1;
}
/**
 * One category, one measure; a second series when two periods are compared.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Bars".
 */
export interface Bars {
  category: Category;
  change_pct?: ChangePct2;
  labels: Labels;
  measure?: Measure2;
  more?: More;
  series: Series;
  title: Title;
  type: Type3;
}
/**
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Series".
 */
export interface Series1 {
  name: Name;
  values: Values;
}
/**
 * A measure over time.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Line".
 */
export interface Line {
  data_to?: DataTo;
  measure?: Measure3;
  partial_periods?: PartialPeriods;
  series: Series2;
  title: Title1;
  type: Type4;
  x: X;
  x_label: XLabel;
}
/**
 * A forecast with its interval, and the actuals where the tool returned them.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Band".
 */
export interface Band {
  actual?: Actual;
  high: High;
  interval?: Interval;
  low: Low;
  measure?: Measure4;
  title: Title2;
  type: Type5;
  value: Value2;
  x: X1;
  x_label: XLabel1;
}
/**
 * Each item's part of the total, for one additive measure over 2+ items, all positive.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Share".
 */
export interface Share {
  basis?: Basis1;
  labels: Labels1;
  measure?: Measure5;
  pct: Pct;
  title: Title3;
  total: Total;
  type: Type6;
  values: Values1;
}
/**
 * A list of names (a graph answer has no numbers), in groups when the rows carry a
 * parent first: provinces under their country. Drawn as chips, never computed.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Names".
 */
export interface Names {
  group_label?: GroupLabel;
  groups: Groups;
  item_label: ItemLabel;
  title: Title4;
  type: Type7;
}
/**
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "NameGroup".
 */
export interface NameGroup {
  items: Items1;
  label?: Label2;
}
/**
 * The rows as returned. Every chart has this twin.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Table".
 */
export interface Table {
  columns: Columns;
  rows: Rows;
  truncated?: Truncated;
  type: Type8;
}
/**
 * The documents an answer cites.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Sources".
 */
export interface Sources {
  items: Items2;
  type: Type9;
}
/**
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Source".
 */
export interface Source {
  id: Id;
  title: Title5;
}
/**
 * Show the work: how the question was read, what ran, what the checker found.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Working".
 */
export interface Working {
  assumptions?: Assumptions;
  check?: Check | null;
  cost_usd?: CostUsd;
  data_as_of?: DataAsOf;
  latency_ms?: LatencyMs;
  model?: Model;
  queries?: Queries;
  route: Route;
  tables?: Tables;
  tool?: Tool;
  type: Type10;
  understood?: Understood;
}
/**
 * The number checker's verdict on the model's last sentence. ``used``: True when that
 * sentence is the answer shown; False when it failed (the number check, or the forecast
 * route's hedge rule) and code or a quote replaced it; None when the answer does not say.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Check".
 */
export interface Check {
  numbers_checked?: NumbersChecked;
  ok: Ok;
  unsupported?: Unsupported;
  used?: Used;
}
/**
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "UnderstoodLine".
 */
export interface UnderstoodLine {
  detail?: Detail;
  meaning: Meaning;
  source?: Source1;
  words: Words;
}
/**
 * A clarifying question, or other ways to ask after a refusal.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Question".
 */
export interface Question {
  choices?: Choices;
  text: Text1;
  type: Type11;
}
/**
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Choice".
 */
export interface Choice {
  label: Label3;
  metric?: Metric;
  question?: Question1;
}
/**
 * No answer: refused, unavailable, over budget. Said plainly, never dressed as an answer.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Notice".
 */
export interface Notice {
  kind: Kind;
  text: Text2;
  type: Type12;
}
/**
 * The completeness verdict (a period that runs past a source's data), written by code.
 * Drawn above the findings. A page that does not know this block skips it; the same notes
 * are also in ``Working.assumptions``, which every page draws.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "DataNotes".
 */
export interface DataNotes {
  basis?: Basis2;
  items: Items3;
  type: Type13;
}
/**
 * Who made the plan and why, its tasks, the run's status and its totals.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Plan".
 */
export interface Plan {
  cost_usd?: CostUsd1;
  model_calls?: ModelCalls;
  ms?: Ms;
  plan_by: PlanBy;
  plan_note?: PlanNote;
  status: Status;
  tasks?: Tasks;
  type: Type14;
  understood?: Understood1;
}
/**
 * One lane of the plan: one agent, one ask, its own steps as it takes them.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "PlanTask".
 */
export interface PlanTask {
  agent: Agent;
  ask: Ask;
  id: Id1;
  label: Label4;
  ms?: Ms1;
  note?: Note2;
  round?: Round;
  status?: Status1;
  steps?: Steps;
}
/**
 * What one task found. ``lines`` are written by code from the rows; ``checked`` is the
 * code checker's verdict on this finding against its own rows (None: nothing to check).
 * ``review_target``: only on a forecast finding outside the band while demand reviews are on;
 * absent from the snapshot otherwise (a page that does not know it ignores it).
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Finding".
 */
export interface Finding {
  agent: Agent1;
  agent_label: AgentLabel;
  checked?: Checked1;
  lines?: Lines;
  note?: Note3;
  queries?: Queries1;
  review_target?: ReviewTarget | null;
  sources?: Sources1;
  status?: Status2;
  table?: Table | null;
  task_id: TaskId;
  title: Title6;
  type: Type15;
}
/**
 * A forecast finding's offer to the demand-planning agent (ADR-0036): the series and the
 * months outside the band, copied from ``WireFinding.review_target``.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "ReviewTarget".
 */
export interface ReviewTarget {
  periods: Periods;
  series_id: SeriesId;
}
/**
 * The answer's own trace as a tree, built by code from the spans of this request (no
 * query to AWS). Drawn under the answer; a page that does not know it skips it.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Trace".
 */
export interface Trace {
  cost_usd?: CostUsd2;
  model_calls?: ModelCalls1;
  spans?: Spans;
  tokens_in?: TokensIn1;
  tokens_out?: TokensOut1;
  total_ms: TotalMs;
  trace_id: TraceId;
  truncated?: Truncated1;
  type: Type16;
}
/**
 * One step of the answer's trace (ADR-0037), numbers and names only: never a question's
 * text, an answer, a user id or an error's message (its type only).
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "TraceSpan".
 */
export interface TraceSpan {
  cost_usd?: CostUsd3;
  depth: Depth;
  detail?: Detail1;
  error?: Error;
  kind: Kind1;
  model?: Model1;
  ms: Ms2;
  name: Name1;
  start_ms: StartMs;
  tokens_in?: TokensIn;
  tokens_out?: TokensOut;
}
