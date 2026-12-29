// How far each step of a case is, read from its live board (agentic_reporting/workflows/tower/board.py).
// The board has one row per step and one per specialist. A step that the case skipped has no row.
import type { NodeState } from "@agentic/console-kit/run-node";
import type { Board, BoardRow, Case, Step } from "@/api/tower";

const NODE: Record<BoardRow["state"], NodeState> = { waiting: "idle", running: "active", done: "done", failed: "failed" };
/** The same in a closed case, where nothing waits or works any more. */
const NODE_CLOSED: Record<BoardRow["state"], NodeState> = { ...NODE, waiting: "unused", running: "stopped" };
const nodeOf = (row: BoardRow, closed: boolean): NodeState => (closed ? NODE_CLOSED : NODE)[row.state];

const ORDER: Step[] = ["open", "investigate", "review", "propose", "rules", "wait_for_person", "act", "close"];
/** Whether the case has left `step` behind. */
export const isPast = (one: Case, step: Step): boolean => ORDER.indexOf(one.status) > ORDER.indexOf(step);

/** An approver said yes. The case keeps its step until the second run begins, and it is kept when that run fails. */
export const saidYes = (one: Pick<Case, "decision">): boolean => !!one.decision && one.decision.decision !== "reject";

/** The step that failed, if one did. */
export const brokenRow = (board: Board | null): BoardRow | undefined => board?.rows.find((row) => row.state === "failed" && !row.specialist);

export type Stage = { state: NodeState; row: BoardRow | null };

/** How far a step is when the board cannot be read: from the step the case itself is at. */
function withoutBoard(one: Case, step: Step): NodeState {
  if (one.status === step) return "active";
  return isPast(one, step) ? "done" : "idle";
}

/** One step of the case. A step that the board has no row for is not needed. */
export function stageOf(one: Case, board: Board | null, step: Step): Stage {
  if (!board) return { state: withoutBoard(one, step), row: null };
  const row = board.rows.find((each) => each.step === step && !each.specialist);
  if (!row) return { state: "unused", row: null };
  return { state: nodeOf(row, !!one.closed_as), row };
}

/** Opening the ticket. It is at work from the yes on, also while the second run is still starting. */
export function ticketStage(one: Case, board: Board | null): Stage {
  const stage = stageOf(one, board, "act");
  return saidYes(one) && stage.state === "idle" ? { ...stage, state: "active" } : stage;
}

type CaseStep = "investigate" | "review" | "decide" | "ticket";

const STEP_AT: Record<Step, CaseStep> = {
  open: "investigate", investigate: "investigate", review: "review", propose: "decide", rules: "decide", wait_for_person: "decide", act: "ticket", close: "decide",
};

/** The one step that is open on the page: the one at work, or the one that tells how a closed case ended. */
export function currentStep(one: Case, board: Board | null): CaseStep {
  if (one.ticket || (saidYes(one) && !one.closed_as)) return "ticket";
  const broken = one.closed_as === "failed" ? brokenRow(board) : undefined;
  return STEP_AT[broken && broken.step !== "open" ? broken.step : one.status];
}

/** The specialists of the investigation, in the board's order. */
export const specialists = (board: Board | null): BoardRow[] => board?.rows.filter((row) => row.step === "investigate" && row.specialist) ?? [];

/** How far one specialist is. One that never started was not asked: the case did not need it. `over`: the
 *  investigation has ended, so a specialist that never reported does not work any more. */
export const laneOf = (row: BoardRow, over: boolean): NodeState => (row.state === "done" && !row.started_at ? "unused" : nodeOf(row, over));

/** The code check has no row of its own. Code is at work when agents have reported and none is working. */
export function checkState(one: Case, board: Board | null): NodeState {
  const { state } = stageOf(one, board, "investigate");
  if (state === "failed" || state === "stopped") return "unused";
  if (state !== "active") return state;
  const rows = specialists(board).map((row) => row.state);
  return rows.some((row) => row !== "waiting") && !rows.includes("running") ? "active" : "idle";
}
