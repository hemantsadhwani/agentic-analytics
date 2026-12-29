// One case on its way through the tower, for the browser: a test moves it, and the page's next look sees it.
// The states are the ones the service really leaves (agentic_reporting/workflows/tower/steps.py and board.py).
import type { Page } from "@playwright/test";
import type { Board, Case, CaseSummary, Step, Summary } from "../../src/api/tower";
import { boardAfterYes, boardAt, boardWithFailed, caseAt, juneBoard, juneCase, notAsked } from "../../src/fixtures/towerPath";
import { tower } from "./mock";

const byStep = tower("cases_by_step") as unknown as Record<Step, Case>;
const boards = tower("boards_by_step") as unknown as Record<Step, Board>;
export const others = tower("other_cases") as unknown as Record<"no_action" | "rejected" | "live_data_gap", Case>;
export const whole = juneCase(byStep.wait_for_person);
/** Code asked three of the four specialists about this month; the fourth was not needed. */
const wholeBoard: Board = juneBoard(boards.wait_for_person);
const NOT_ASKED = "relationships";

export const JIRA: NonNullable<Case["ticket"]> = { id: "SCT-12", backend: "jira", url: "https://example.atlassian.net/browse/SCT-12", status: "open", note: "" };
export const NOT_OPENED = "The ticket could not be opened yet. The yes is kept: send it again in two minutes.";

const lineOf = (one: Case): CaseSummary => ({
  id: one.id, kind: one.kind, title: one.title, series: one.series, month: one.month, status: one.status,
  closed_as: one.closed_as ?? null, replay_run: one.replay_run ?? "", opened_at: one.opened_at, closes_at: one.closes_at,
});

/** The month's other cases stay behind the first one, so the list looks like a real run. */
const behind = (["investigate", "review", "rules", "propose"] as const).map((step) => lineOf(caseAt(byStep[step], "open")));

export class TowerCase {
  one: Case = caseAt(whole, "open");
  board: Board = boardAt(wholeBoard, "open");
  /** how many of the run's cases the list shows */
  appeared = 0;
  decisions: unknown[] = [];

  /** Moves the case to `status`; `working` names the specialists that have not reported yet. */
  at(status: Step, more: Partial<Case> = {}, working: string[] = []) {
    this.one = caseAt(whole, status, more);
    this.board = notAsked(boardAt(wholeBoard, status, working), NOT_ASKED);
  }

  /** The approver's yes is kept, and the second run has not begun. */
  saidYes(sent: Partial<NonNullable<Case["decision"]>>) {
    this.at("wait_for_person", { decision: { decision: "approve", reason: null, edited_title: null, edited_body: null, ...sent, by: "u:asha", at: new Date().toISOString() } });
    this.board = notAsked(boardAfterYes(wholeBoard), NOT_ASKED);
  }

  /** The ticket system did not answer, `minutesAgo` minutes after the yes. */
  ticketFailed(minutesAgo: number) {
    this.at("act", { decision: { decision: "approve", reason: null, edited_title: null, edited_body: null, by: "u:asha", at: new Date(Date.now() - minutesAgo * 60_000).toISOString() } });
    this.board = boardWithFailed(this.board, "act", NOT_OPENED);
  }

  /** Shows a closed case: its board has the rows of the steps it did, then the last one. `failure`: the last step
   *  before the end failed, and why. */
  closed(one: Case, did: Step[], failure = "") {
    this.one = one;
    const board = notAsked(boardAt(wholeBoard, "close"), NOT_ASKED);
    const last = did.at(-1)!;
    const shown = failure ? boardWithFailed(board, last, failure) : board;
    this.board = { ...shown, case_id: one.id, status: "close", rows: shown.rows.filter((row) => row.step === "close" || did.includes(row.step)) };
  }

  /** The tiles, counted from the cases that have appeared. */
  private summary(): Summary {
    const working = this.board.rows.filter((row) => row.state === "running" && (row.specialist || row.step === "review" || row.step === "propose")).length;
    const waiting = this.one.status === "wait_for_person" && !this.one.decision ? 1 : 0;
    const closed = this.one.status === "close" ? 1 : 0;
    return { open_cases: this.appeared && this.appeared - closed, approvals_waiting: this.appeared ? waiting : 0, agents_at_work: this.appeared ? working : 0, cost_today_usd: this.appeared ? this.board.cost_usd : 0 };
  }

  /** Answers the tower's routes of this case from now on. Call it after `installMocks`. */
  async install(page: Page) {
    const json = (body: unknown, status = 200) => ({ status, contentType: "application/json", body: JSON.stringify(body) });
    await page.route("**/api/tower/summary", (route) => route.fulfill(json(this.summary())));
    await page.route("**/api/tower/replay", (route) => route.fulfill(json(tower("replay"), 202)));
    await page.route("**/api/tower/warmup", (route) => route.fulfill(json(tower("replay"), 202)));
    await page.route("**/api/tower/cases", (route) => route.fulfill(json({ cases: [lineOf(this.one), ...behind].slice(0, this.appeared) })));
    await page.route(/\/api\/tower\/cases\/[^/]+$/, (route) => route.fulfill(json(this.one)));
    await page.route(/\/api\/tower\/cases\/[^/]+\/board$/, (route) => route.fulfill(json(this.board)));
    await page.route(/\/api\/tower\/cases\/[^/]+\/decision$/, (route) => {
      const sent = route.request().postDataJSON() as Partial<NonNullable<Case["decision"]>>;
      this.decisions.push(sent);
      this.saidYes(sent);
      return route.fulfill(json(this.one));
    });
  }
}
