// Pictures for a person to look at, light and dark: the demo path in web/screenshots/final/, and every other
// state in web/screenshots/tower/.
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";
import type { Case, Step } from "../../src/api/tower";
import { caseAt } from "../../src/fixtures/towerPath";
import { installMocks, type MockOptions } from "./mock";
import { JIRA, TowerCase, others, whole } from "./tower_case";

const OUT = path.resolve(import.meta.dirname, "../../screenshots/tower");
const FINAL = path.resolve(import.meta.dirname, "../../screenshots/final");
const APPROVER: MockOptions = { signedIn: { approver: true, name: "Asha" } };
const YES: Case["decision"] = { decision: "approve", by: "u:asha", at: "2026-12-29T09:31:00Z" };
const refusedRules = whole.rules?.map((rule) => (rule.rule === "daily_cap" ? { ...rule, passed: false, reason: "Today's 20 tickets are used up. They start again at 00:00 UTC." } : rule));
const draftRefused = { ...whole.action!, draft_refused: "The model's draft was not used: it gave no usable reply. Code wrote this text from the facts." };
const BUILTIN = { id: "T-d9fb0fc2d7", backend: "builtin" as const, url: `/cases/${whole.id}`, status: "open" as const, note: "Jira's limit of 5 tickets a day was reached, so the built-in store was used." };
const NOTHING = { finding: null, review: null, action: null, rules: [] };
const LIMIT = "Today's replays for visitors are used up. They start again at 00:00 UTC.";

type Shot = { name: string; path?: string; as?: MockOptions; set?: (tower: TowerCase) => void; then?: (page: Page) => Promise<void> };

const press = (name: string) => (page: Page) => page.getByRole("button", { name }).click();
const run = press("Run tonight's close");
const at = `/cases/${whole.id}`;
const closed = (more: Partial<Case>) => caseAt(whole, "close", more);
const UP_TO_RULES: Step[] = ["open", "investigate", "review", "propose", "rules"];
const TO_THE_WAIT: Step[] = [...UP_TO_RULES, "wait_for_person"];

/** Every state that the demo path's own pictures ("v" below) do not show. */
const SHOTS: Shot[] = [
  { name: "01-visitor-first-look", as: {} },
  { name: "02-code-check", set: (t) => { t.appeared = 5; t.at("investigate"); }, then: run },
  { name: "03-reject", path: at, set: (t) => t.at("wait_for_person"), then: press("Reject") },
  { name: "04-draft-refused", path: at, set: (t) => t.at("wait_for_person", { action: draftRefused }) },
  { name: "05-visitor-cannot-decide", as: {}, path: at, set: (t) => t.at("wait_for_person") },
  { name: "06-not-an-approver", as: { signedIn: { approver: false, name: "Ravi" } }, path: at, set: (t) => t.at("wait_for_person") },
  { name: "07-ticket-not-opened", path: at, set: (t) => t.ticketFailed(1) },
  { name: "08-ticket-send-again", path: at, set: (t) => t.ticketFailed(3) },
  { name: "09-ticket-built-in-because-jira-is-full", path: at, set: (t) => t.closed(closed({ closed_as: "ticket_opened", decision: YES, ticket: BUILTIN }), [...TO_THE_WAIT, "act"]) },
  { name: "10-outcome", path: at, set: (t) => t.closed(closed({ closed_as: "ticket_opened", decision: YES, ticket: { ...JIRA, status: "closed" }, outcome: "cause_confirmed" }), [...TO_THE_WAIT, "act"]) },
  { name: "11-refused-by-rules", path: at, set: (t) => t.closed(closed({ closed_as: "refused_by_rules", rules: refusedRules }), UP_TO_RULES) },
  { name: "12-no-action", path: at, set: (t) => t.closed(others.no_action, UP_TO_RULES.slice(0, -1)) },
  { name: "13-rejected", path: at, set: (t) => t.closed(others.rejected, TO_THE_WAIT) },
  { name: "14-not-decided", path: at, set: (t) => t.closed(closed({ closed_as: "not_decided" }), TO_THE_WAIT) },
  { name: "15-failed", path: at, set: (t) => t.closed(closed({ closed_as: "failed", ...NOTHING }), ["open", "investigate"], "This step failed.") },
  { name: "16-daily-limit-stopped-a-case", path: at, set: (t) => t.closed(closed({ closed_as: "failed", ...NOTHING }), ["open"], LIMIT) },
  { name: "17-missing-data-live", path: at, set: (t) => { t.at("wait_for_person"); t.one = others.live_data_gap; t.board = { ...t.board, case_id: t.one.id, rows: t.board.rows.filter((row) => row.step !== "review") }; } },
  { name: "18-no-verdict", path: at, set: (t) => { t.at("wait_for_person", { review: null }); t.board = { ...t.board, rows: t.board.rows.map((row) => (row.step === "review" ? { ...row, found: "The demand agent did not answer, so the case goes on without its review." } : row)) }; } },
  { name: "21-cases", path: "/cases", as: APPROVER },
];

/** What the button answers when no run can start. */
const NO_RUN = [
  ["19-daily-limit", 429, LIMIT],
  ["19-switched-off", 409, "The control tower is switched off here."],
  ["19-nothing-to-replay", 409, "There is no month with sales outside their forecast range to replay."],
] as const;

async function shoot(page: Page, name: string, scheme: string) {
  await page.waitForTimeout(700); // the smooth scroll and the cards' entrance
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: path.join(OUT, `${name}-${scheme}.png`), fullPage: true });
}

for (const colorScheme of ["light", "dark"] as const) {
  test.describe(`the tower's pictures, ${colorScheme}`, () => {
    test.use({ colorScheme, viewport: { width: 1280, height: 900 } });
    for (const shot of SHOTS) {
      test(`${shot.name}`, async ({ page }) => {
        await installMocks(page, shot.as ?? APPROVER);
        const tower = new TowerCase();
        if (shot.name !== "21-cases") await tower.install(page);
        shot.set?.(tower);
        await page.goto(shot.path ?? "/");
        await shot.then?.(page);
        await expect(page.getByText(/^Loading/)).toHaveCount(0);
        await shoot(page, shot.name, colorScheme);
      });
    }

    for (const [name, status, message] of NO_RUN) {
      test(name, async ({ page }) => {
        await installMocks(page);
        await new TowerCase().install(page);
        await page.route("**/api/tower/replay", (route) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify({ error: "limit", message }) }));
        await page.goto("/");
        await run(page);
        await expect(page.getByText(message)).toBeVisible();
        await shoot(page, name, colorScheme);
      });
    }

    test("20-connection-dropped", async ({ page }) => {
      await installMocks(page, APPROVER);
      const tower = new TowerCase();
      tower.at("review");
      await tower.install(page);
      await page.goto(at);
      await expect(page.getByText("The forecast team's agent is checking its forecast.")).toBeVisible();
      await page.route("**/api/tower/**", (route) => route.abort());
      await expect(page.getByText(/^The connection dropped/)).toBeVisible();
      await shoot(page, "20-connection-dropped", colorScheme);
    });

    test("22-phone", async ({ page }) => {
      await page.setViewportSize({ width: 375, height: 800 });
      await installMocks(page, APPROVER);
      const tower = new TowerCase();
      tower.at("wait_for_person");
      await tower.install(page);
      await page.goto(at);
      await expect(page.getByRole("button", { name: "Approve" })).toBeVisible();
      await shoot(page, "22-phone", colorScheme);
    });

    test("23-loading-on-a-slow-network", async ({ page }) => {
      await installMocks(page, APPROVER);
      await page.route("**/api/tower/**", () => new Promise(() => {}));
      await page.goto(at);
      await expect(page.getByText("Loading the case…")).toBeVisible();
      await shoot(page, "23-loading-on-a-slow-network", colorScheme);
    });

    // What a viewer really sees on a shared screen, from the button to Quality, with nobody scrolling.
    test("v: the path on one screen", async ({ page }) => {
      test.slow();
      await page.setViewportSize({ width: 1366, height: 768 });
      await installMocks(page, APPROVER);
      const tower = new TowerCase();
      await tower.install(page);
      const atWork = page.locator("[data-current=true]");
      const see = async (name: string, step?: string) => {
        if (step) await expect(atWork.getByRole("heading", { level: 3 })).toHaveText(step);
        await page.waitForTimeout(1200); // the view follows smoothly
        await page.screenshot({ path: path.join(FINAL, `${name}-${colorScheme}.png`) });
        if (step) await expect(page.getByRole("heading", { level: 2, name: whole.title })).toBeInViewport({ ratio: 1 });
        if (step) await expect(atWork).toBeInViewport({ ratio: 1 });
      };
      await page.goto("/");
      await expect(page.getByRole("img", { name: /^How the work goes/ })).toBeInViewport({ ratio: 1 });
      await see("1-first-look");
      await run(page);
      await see("2-code-compares-the-month");
      tower.appeared = 5;
      await see("3-cases-appear", "Agents investigate");
      tower.at("investigate", {}, ["sales", "forecast", "documents"]);
      await see("4-agents-at-work", "Agents investigate");
      tower.at("investigate", {}, ["sales"]);
      await see("5-agents-report", "Agents investigate");
      tower.at("review");
      await see("6-hand-off-to-the-forecast-team", "Forecast team's agent");
      tower.at("wait_for_person");
      await see("7-waits-for-a-person", "Propose one ticket");
      await page.getByRole("button", { name: "Edit" }).click();
      await page.getByRole("textbox", { name: "Title" }).fill("Reseller sales fell in June 2013: 16% under forecast");
      await page.getByRole("radio", { name: "Wrong emphasis" }).check();
      await see("8-edit", "Propose one ticket");
      await page.getByRole("button", { name: "Approve with these changes" }).click();
      await see("9-ticket-is-being-opened", "Open the ticket");
      tower.at("close", { closed_as: "ticket_opened", decision: tower.one.decision, ticket: JIRA });
      await see("10-ticket-and-how-it-ran", "Open the ticket");
      await expect(page.getByRole("region", { name: "How this case ran" })).toBeInViewport({ ratio: 1 });
      for (const [name, menu] of [["11-quality", "Quality"], ["12-approvals", "Approvals"], ["13-agents", "Agents"]] as const) {
        await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: menu, exact: true }).click();
        await expect(page.getByRole("heading", { level: 1, name: menu })).toBeInViewport({ ratio: 1 }); // a new screen starts at its top
        await see(name);
      }
    });
  });
}
