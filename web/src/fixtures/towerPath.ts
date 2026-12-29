// One case at any moment of its way, cut back from a case that has already gone further. The generated
// fixtures hold one case per step, each a different one; the demo path follows a single case.
// The whole case and board are passed in, so the browser tests (which cannot import JSON) use this too.
import type { Board, Case, Step } from "@/api/tower";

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

/** The board at `status`. `working` names the specialists that have not reported yet. */
export function boardAt(whole: Board, status: Step, working: string[] = []): Board {
  const place = ORDER.indexOf(status);
  const rows = whole.rows.map((row) => {
    const ahead = ORDER.indexOf(row.step) - place;
    const reported = !!row.specialist && !working.includes(row.specialist);
    if (ahead < 0 || (ahead === 0 && (reported || status === "close"))) return { ...row, state: "done" as const, seconds: row.seconds ?? 0.9 };
    if (ahead === 0) return { ...row, state: "running" as const, started_at: new Date().toISOString(), seconds: null, found: "" };
    return { ...row, state: "waiting" as const, started_at: null, seconds: null, found: "" };
  });
  return { ...whole, status, rows };
}
