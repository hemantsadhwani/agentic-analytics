// How far each step of a case is, read from its live board.
import type { NodeState } from "@agentic/console-kit/run-node";
import type { Board, BoardRow, Case, Step } from "@/api/tower";

const NODE: Record<BoardRow["state"], NodeState> = { waiting: "idle", running: "active", done: "done", failed: "failed" };

export type Stage = { state: NodeState; row: BoardRow | null };

/** The same in a closed case, where nothing waits or works any more. */
const NODE_CLOSED: Record<BoardRow["state"], NodeState> = { ...NODE, waiting: "unused", running: "stopped" };

/** One row of the board as the page draws it. */
export const nodeOf = (row: BoardRow, closed: boolean): NodeState => (closed ? NODE_CLOSED : NODE)[row.state];

const ORDER: Step[] = ["open", "investigate", "review", "propose", "rules", "wait_for_person", "act", "close"];

/** How far a step is when the board cannot be read: from the step the case itself is at. */
function withoutBoard(one: Case, step: Step): NodeState {
  const ahead = ORDER.indexOf(one.status) - ORDER.indexOf(step);
  if (ahead === 0) return "active";
  return ahead > 0 ? "done" : "idle";
}

/** One step of the case. A step that the board has no row for is not needed. */
export function stageOf(one: Case, board: Board | null, step: Step): Stage {
  if (!board) return { state: withoutBoard(one, step), row: null };
  const row = board.rows.find((each) => each.step === step && !each.specialist);
  if (!row) return { state: "unused", row: null };
  return { state: nodeOf(row, !!one.closed_as), row };
}

export type CaseStep = "investigate" | "review" | "decide" | "ticket";

const STEP_AT: Record<Exclude<Step, "close">, CaseStep> = {
  open: "investigate", investigate: "investigate", review: "review", propose: "decide", rules: "decide", wait_for_person: "decide", act: "ticket",
};

/** The one step that is open on the page: the one at work, or the one that tells how a closed case ended. */
export function currentStep(one: Case): CaseStep {
  if (one.status !== "close") return STEP_AT[one.status];
  if (one.ticket) return "ticket";
  if (one.closed_as !== "failed" || one.action) return "decide";
  return one.finding && one.kind === "outside_range" && !one.review ? "review" : one.finding ? "decide" : "investigate";
}

/** The specialists of the investigation, in the board's order. */
export const specialists = (board: Board | null): BoardRow[] => board?.rows.filter((row) => row.step === "investigate" && row.specialist) ?? [];

/** Code checks the finding after every specialist has reported and before the investigation is done. */
export function checkState(one: Case, board: Board | null): NodeState {
  const { state } = stageOf(one, board, "investigate");
  if (state === "failed" || state === "stopped") return "unused";
  if (state !== "active") return state;
  const reported = specialists(board).every((row) => row.state === "done" || row.state === "failed");
  return reported ? "active" : "idle";
}
