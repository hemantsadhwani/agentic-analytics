// One case on its way through the tower, for the browser: a test moves it, and the page's next look sees it.
import type { Page } from "@playwright/test";
import type { Board, Case, CaseSummary, Step, Summary } from "../../src/api/tower";
import { boardAt, caseAt } from "../../src/fixtures/towerPath";
import { tower } from "./mock";

const byStep = tower("cases_by_step") as unknown as Record<Step, Case>;
const boards = tower("boards_by_step") as unknown as Record<Step, Board>;
export const others = tower("other_cases") as unknown as Record<"no_action" | "rejected" | "live_data_gap", Case>;
export const whole = byStep.wait_for_person;
const wholeBoard: Board = { ...boards.close, case_id: whole.id };

export const JIRA: NonNullable<Case["ticket"]> = { id: "SCT-12", backend: "jira", url: "https://example.atlassian.net/browse/SCT-12", status: "open" };

const lineOf = (one: Case): CaseSummary => ({
  id: one.id, kind: one.kind, title: one.title, series: one.series, month: one.month, status: one.status,
  closed_as: one.closed_as ?? null, replay_run: one.replay_run ?? "", opened_at: one.opened_at, closes_at: one.closes_at,
});

/** The month's other cases stay behind the first one, so the list looks like a real run. */
const behind = (["rules", "propose", "review", "investigate"] as const).map((step) => lineOf(caseAt(byStep[step], "open")));

export class TowerCase {
  one: Case = caseAt(whole, "open");
  board: Board = boardAt(wholeBoard, "open");
  /** how many of the run's cases the list shows */
  appeared = 0;
  decisions: unknown[] = [];

  /** Moves the case to `status`; `working` names the specialists that have not reported yet. */
  at(status: Step, more: Partial<Case> = {}, working: string[] = []) {
    this.one = caseAt(whole, status, more);
    this.board = boardAt(wholeBoard, status, working);
  }

  /** Shows a case as it is, with a board that ends at `status`. `failure`: that step failed, and why. */
  show(one: Case, status: Step, without: Step[] = [], failure = "") {
    this.one = one;
    const { rows } = boardAt({ ...wholeBoard, case_id: one.id }, status);
    const last = (row: Board["rows"][number]) => row.step === status && !row.specialist;
    const shown = failure ? rows.map((row) => (last(row) ? { ...row, state: "failed" as const, seconds: 20.1, found: failure } : row)) : rows;
    this.board = { ...wholeBoard, case_id: one.id, status: one.status, rows: shown.filter((row) => !without.includes(row.step)) };
  }

  /** The tiles, counted from the cases that have appeared. */
  private summary(): Summary {
    const working = this.board.rows.filter((row) => row.state === "running" && (row.specialist || row.step === "review" || row.step === "propose")).length;
    const waiting = this.one.status === "wait_for_person" ? 1 : 0;
    const closed = this.one.status === "close" ? 1 : 0;
    return { open_cases: this.appeared && this.appeared - closed, approvals_waiting: this.appeared ? waiting : 0, agents_at_work: this.appeared ? working : 0, cost_today_usd: this.appeared ? this.board.cost_usd : 0 };
  }

  /** Answers the tower's routes of this case from now on. Call it after `installMocks`. */
  async install(page: Page) {
    const json = (body: unknown, status = 200) => ({ status, contentType: "application/json", body: JSON.stringify(body) });
    await page.route("**/api/tower/summary", (route) => route.fulfill(json(this.summary())));
    await page.route("**/api/tower/replay", (route) => route.fulfill(json(tower("replay"), 202)));
    await page.route("**/api/tower/warmup", (route) => route.fulfill(json(tower("replay"), 202)));
    await page.route("**/api/tower/cases", (route) => route.fulfill(json({ cases: [lineOf(this.one), ...behind].slice(0, this.appeared).reverse() })));
    await page.route(/\/api\/tower\/cases\/[^/]+$/, (route) => route.fulfill(json(this.one)));
    await page.route(/\/api\/tower\/cases\/[^/]+\/board$/, (route) => route.fulfill(json(this.board)));
    await page.route(/\/api\/tower\/cases\/[^/]+\/decision$/, (route) => {
      const sent = route.request().postDataJSON() as Partial<NonNullable<Case["decision"]>>;
      this.decisions.push(sent);
      this.at("act", { decision: { decision: "approve", ...sent, by: "u:asha", at: "2026-12-29T09:31:00Z" } });
      return route.fulfill(json(this.one));
    });
  }
}
