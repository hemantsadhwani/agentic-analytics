// One case at any moment of its way, cut back from a case that has already gone further. The generated
// fixtures hold one case per step, each a different one; the demo path follows a single case.
// The whole case and board are passed in, so the browser tests (which cannot import JSON) use this too.
import type { Board, BoardRow, Case, Step } from "@/api/tower";

const ORDER: Step[] = ["open", "investigate", "review", "propose", "rules", "wait_for_person", "act", "close"];
const reached = (now: Step, step: Step) => ORDER.indexOf(now) >= ORDER.indexOf(step);

/** `whole` as it was at `status`: what a later step adds is not there yet. */
export function caseAt(whole: Case, status: Step, more: Partial<Case> = {}): Case {
  return {
    ...whole,
    status,
    closed_as: null,
    finding: reached(status, "review") ? whole.finding : null,
    review: reached(status, "propose") ? whole.review : null,
    action: reached(status, "rules") ? whole.action : null,
    rules: reached(status, "wait_for_person") ? whole.rules : [],
    decision: null,
    ticket: null,
    outcome: null,
    ...more,
  };
}

const done = (row: BoardRow): BoardRow => ({ ...row, state: "done", seconds: row.seconds ?? 0.9 });
const running = (row: BoardRow): BoardRow => ({ ...row, state: "running", started_at: new Date().toISOString(), seconds: null, found: "" });
const waiting = (row: BoardRow): BoardRow => ({ ...row, state: "waiting", started_at: null, seconds: null, found: "" });

/** The board at `status`. `working` names the specialists that have not reported yet. One that was never asked
 *  waits until the investigation is over, and then its row says so. */
export function boardAt(whole: Board, status: Step, working: string[] = []): Board {
  const place = ORDER.indexOf(status);
  const rows = whole.rows.map((row) => {
    const ahead = ORDER.indexOf(row.step) - place;
    if (row.specialist && !row.started_at) return ahead < 0 ? row : waiting(row);
    const reported = !!row.specialist && !working.includes(row.specialist);
    if (ahead < 0 || (ahead === 0 && (reported || status === "close"))) return done(row);
    return ahead === 0 ? running(row) : waiting(row);
  });
  return { ...whole, status, rows };
}

/** The same board when the relationship analyst was asked too. The examples come from a computer without a
 *  knowledge graph, where it never is. */
export const withFourAsked = (board: Board): Board => {
  const asked = { state: "done", started_at: "2026-12-29T09:24:10Z", seconds: 4.2, found: "Bikes holds these product subcategories: Mountain Bikes, Road Bikes, Touring Bikes." } as const;
  return { ...board, rows: board.rows.map((row) => (row.specialist === "relationships" ? { ...row, ...asked } : row)) };
};

/** The board after the approver's yes and before the second run: the wait is over, no step has begun. */
export function boardAfterYes(whole: Board): Board {
  const board = boardAt(whole, "act");
  return { ...board, status: "wait_for_person", rows: board.rows.map((row) => (row.step === "act" ? waiting(row) : row)) };
}

/** The board with one step failed, and the sentence that the service left there. */
export const boardWithFailed = (board: Board, step: Step, found: string): Board => ({
  ...board,
  rows: board.rows.map((row) => (row.step === step && !row.specialist ? { ...row, state: "failed", seconds: 6.1, found } : row)),
});
