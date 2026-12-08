/* GENERATED from blocks.schema.json (python -m agentic_reporting.blocks --schema) by
 * scripts/gen-blocks.mjs. Do not edit: change agentic_reporting/blocks.py, then `npm run gen`. */

export type Checked = boolean | null;
export type Text = string;
export type Type = "summary";
export type Change = number | null;
export type ChangePct = number | null;
export type Earlier = number | null;
export type Label = string;
export type Measure = string | null;
export type Note = string | null;
export type Type1 = "tile";
export type Value = number | string;
export type Category = string;
export type ChangePct1 = (number | null)[] | null;
export type Labels = string[];
export type Measure1 = string | null;
export type More = number;
/**
 * @minItems 1
 * @maxItems 2
 */
export type Series = [Series1] | [Series1, Series1];
export type Name = string;
export type Values = (number | null)[];
export type Title = string;
export type Type2 = "bars";
export type Measure2 = string | null;
/**
 * @minItems 1
 */
export type Series2 = [Series1, ...Series1[]];
export type Title1 = string;
export type Type3 = "line";
export type X = string[];
export type XLabel = string;
export type Actual = (number | null)[] | null;
export type High = (number | null)[];
export type Interval = string | null;
export type Low = (number | null)[];
export type Measure3 = string | null;
export type Title2 = string;
export type Type4 = "band";
export type Value1 = (number | null)[];
export type X1 = string[];
export type XLabel1 = string;
export type Columns = string[];
export type Rows = unknown[][];
export type Truncated = boolean;
export type Type5 = "table";
export type Id = string;
export type Title3 = string;
export type Items = Source[];
export type Type6 = "sources";
export type Assumptions = string[];
export type NumbersChecked = number;
export type Ok = boolean;
export type Unsupported = string[];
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
export type Type7 = "working";
export type Detail = string;
export type Meaning = string;
export type Source1 = string;
export type Words = string;
export type Understood = UnderstoodLine[];
export type Label1 = string;
export type Metric = string | null;
export type Question1 = string | null;
export type Choices = Choice[];
export type Text1 = string;
export type Type8 = "question";
export type Kind = "refused" | "unavailable" | "limit" | "error";
export type Text2 = string;
export type Type9 = "notice";
export type Blocks = (
  Summary | Tile | Bars | Line | Band | Table | Sources | Working | Question | Notice
)[];
export type Question2 = string;
export type Status = string;
export type Thread = string | null;
export type Version = 1;

/**
 * The state the AG-UI stream carries once the answer is checked (``STATE_SNAPSHOT``).
 */
export interface AnswerState {
  blocks: Blocks;
  question: Question2;
  status: Status;
  thread?: Thread;
  version?: Version;
}
/**
 * The answer in words. ``checked`` is the checker's verdict on the numbers in ``text``.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Summary".
 */
export interface Summary {
  checked?: Checked;
  text: Text;
  type: Type;
}
/**
 * One number, and its change against the earlier period when the question compared.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Tile".
 */
export interface Tile {
  change?: Change;
  change_pct?: ChangePct;
  earlier?: Earlier;
  label: Label;
  measure?: Measure;
  note?: Note;
  type: Type1;
  value: Value;
}
/**
 * One category, one measure; a second series when two periods are compared.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Bars".
 */
export interface Bars {
  category: Category;
  change_pct?: ChangePct1;
  labels: Labels;
  measure?: Measure1;
  more?: More;
  series: Series;
  title: Title;
  type: Type2;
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
  measure?: Measure2;
  series: Series2;
  title: Title1;
  type: Type3;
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
  measure?: Measure3;
  title: Title2;
  type: Type4;
  value: Value1;
  x: X1;
  x_label: XLabel1;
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
  type: Type5;
}
/**
 * The documents an answer cites.
 *
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Sources".
 */
export interface Sources {
  items: Items;
  type: Type6;
}
/**
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Source".
 */
export interface Source {
  id: Id;
  title: Title3;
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
  type: Type7;
  understood?: Understood;
}
/**
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Check".
 */
export interface Check {
  numbers_checked?: NumbersChecked;
  ok: Ok;
  unsupported?: Unsupported;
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
  type: Type8;
}
/**
 * This interface was referenced by `AnswerState`'s JSON-Schema
 * via the `definition` "Choice".
 */
export interface Choice {
  label: Label1;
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
  type: Type9;
}
