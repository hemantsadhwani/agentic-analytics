// Friendly names for the GENERATED block types (types.ts, from agentic_reporting/agents/sales_chat/blocks.py).
// Nothing here declares a field: change blocks.py and run `npm run gen`.
import type { AnswerState as GenAnswerState, Series1 } from "./types";

export type {
  Summary,
  Tile,
  Kpis,
  Kpi,
  Share,
  Names,
  NameGroup,
  Bars,
  Line,
  Band,
  Table,
  Sources,
  Source,
  Working,
  Question,
  Notice,
  Check,
  Choice,
  UnderstoodLine,
  Plan,
  PlanTask,
  Finding,
  DataNotes,
  Trace,
  TraceSpan,
} from "./types";

export type AnswerState = GenAnswerState;
export type Block = GenAnswerState["blocks"][number];
export type BlockType = Block["type"];
export type Series = Series1;
export type ChartBlock = Extract<Block, { type: "bars" | "line" | "band" | "tile" | "share" }>;

export const BLOCKS_VERSION = 1;

/** A STATE_SNAPSHOT's snapshot is trusted only in shape: version 1, a status, a list of blocks.
 *  Each block is drawn by its registered component; an unknown type gets the quiet fallback. */
export function isAnswerState(v: unknown): v is AnswerState {
  if (typeof v !== "object" || v === null) return false;
  const s = v as Record<string, unknown>;
  return (
    (s.version === undefined || s.version === BLOCKS_VERSION) &&
    typeof s.status === "string" &&
    typeof s.question === "string" &&
    Array.isArray(s.blocks) &&
    s.blocks.every((b) => typeof b === "object" && b !== null)
  );
}
