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

/** The board at `status`. `working` names the specialists that have not reported yet. */
export function boardAt(whole: Board, status: Step, working: string[] = []): Board {
  const place = ORDER.indexOf(status);
  const rows = whole.rows.map((row) => {
    const ahead = ORDER.indexOf(row.step) - place;
    const reported = !!row.specialist && !working.includes(row.specialist);
    if (ahead < 0 || (ahead === 0 && (reported || status === "close"))) return done(row);
    return ahead === 0 ? running(row) : waiting(row);
  });
  return { ...whole, status, rows };
}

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

/** The board of a case that did not need this specialist. */
export const notAsked = (board: Board, specialist: string): Board => {
  const over = board.rows.some((row) => row.step === "investigate" && !row.specialist && row.state !== "running" && row.state !== "waiting");
  return { ...board, rows: board.rows.map((row) => (row.specialist === specialist ? { ...waiting(row), ...(over ? { state: "done", found: "Was not asked this time." } : {}) } : row)) };
};

// What the tower said about all products in June 2013 when the whole workflow ran offline on the sample
// data, with recorded replies in place of the models (eval/tower_world.py, 29 Dec 2026).
const JUNE_SENTENCES = [
  "Total units sold fell from 14,973 in May 2013 to 9,662 in June 2013 (-5,311, -35.5%).",
  "By channel: Reseller -5,937 (111.8% of the fall); Internet +626 (moved the other way).",
  "Forecast check: the actual 9,662 total units in June 2013 was outside the 80% band the forecast expected (p50 11,505).",
];
const JUNE_FOUND: Record<string, string> = {
  open: "The case may run.",
  investigate: JUNE_SENTENCES[0]!,
  sales: "Reseller: 10,574 to 4,637, change -5,937, 111.8% of the fall",
  forecast: "Forecast for total units in 2013-06 (p50): 11,505; actual 9,662: outside the 80% band.",
  documents: "No promotion or data note was recorded for this scope in the two periods.",
  review: "Watch this forecast for another month.",
  propose: "One ticket for sales-manager/all-regions.",
  rules: "6 of 6 rules passed.",
};

/** The June case with the sentences it really got. */
export const juneCase = (whole: Case): Case => ({ ...whole, finding: whole.finding && { ...whole.finding, sentences: JUNE_SENTENCES } });

/** The June board with the lines it really got. */
export const juneBoard = (whole: Board): Board => ({ ...whole, rows: whole.rows.map((row) => ({ ...row, found: JUNE_FOUND[row.specialist || row.step] ?? "" })) });
