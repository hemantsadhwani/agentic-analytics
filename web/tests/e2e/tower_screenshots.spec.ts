// Pictures of the demo path for a person to look at: every state, light and dark, in web/screenshots/tower/.
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";
import type { Case } from "../../src/api/tower";
import { caseAt } from "../../src/fixtures/towerPath";
import { installMocks, type MockOptions } from "./mock";
import { JIRA, TowerCase, others, whole } from "./tower_case";

const OUT = path.resolve(import.meta.dirname, "../../screenshots/tower");
const APPROVER: MockOptions = { signedIn: { approver: true, name: "Asha" } };
const YES: Case["decision"] = { decision: "approve", by: "u:asha", at: "2026-12-29T09:31:00Z" };
const refusedRules = whole.rules?.map((rule) => (rule.rule === "daily_cap" ? { ...rule, passed: false, reason: "Today's limit of 20 tickets is reached." } : rule));

type Shot = { name: string; path?: string; as?: MockOptions; set?: (tower: TowerCase) => void; then?: (page: Page) => Promise<void> };

const press = (name: string) => (page: Page) => page.getByRole("button", { name }).click();
const run = press("Run tonight's close");
const at = `/cases/${whole.id}`;
const closed = (more: Partial<Case>) => caseAt(whole, "close", more);

const SHOTS: Shot[] = [
  { name: "01-control-room-first-look", as: {} },
  { name: "02-run-started", then: run },
  { name: "03-cases-appear", set: (t) => { t.appeared = 5; }, then: run },
  { name: "04-four-agents-at-work", set: (t) => { t.appeared = 5; t.at("investigate", {}, ["sales", "documents"]); }, then: run },
  { name: "05-code-check", set: (t) => { t.appeared = 5; t.at("investigate"); }, then: run },
  { name: "06-hand-off", set: (t) => { t.appeared = 5; t.at("review"); }, then: run },
  { name: "07-waits-for-a-person", set: (t) => { t.appeared = 5; t.at("wait_for_person"); }, then: run },
  { name: "08-edit", path: at, set: (t) => t.at("wait_for_person"), then: press("Edit") },
  { name: "09-reject", path: at, set: (t) => t.at("wait_for_person"), then: press("Reject") },
  { name: "10-ticket-being-opened", path: at, set: (t) => t.at("act", { decision: YES }) },
  { name: "11-ticket-in-jira", set: (t) => { t.appeared = 5; t.show(closed({ closed_as: "ticket_opened", decision: YES, ticket: JIRA }), "close"); }, then: run },
  { name: "12-visitor-cannot-decide", as: {}, path: at, set: (t) => t.at("wait_for_person") },
  { name: "13-refused-by-rules", path: at, set: (t) => t.show(closed({ closed_as: "refused_by_rules", rules: refusedRules }), "rules") },
  { name: "14-no-action", path: at, set: (t) => t.show(others.no_action, "propose") },
  { name: "15-rejected", path: at, set: (t) => t.show(others.rejected, "act") },
  { name: "16-outcome", path: at, set: (t) => t.show(closed({ closed_as: "ticket_opened", decision: YES, ticket: { ...JIRA, status: "closed" }, outcome: "cause_confirmed" }), "close") },
  { name: "17-missing-data-live", path: at, set: (t) => t.show(others.live_data_gap, "wait_for_person", ["review"]) },
  { name: "18-failed", path: at, set: (t) => t.show(closed({ closed_as: "failed", finding: null, review: null, action: null, rules: [] }), "investigate", [], "The sales data did not answer in time.") },
  { name: "21-cases", path: "/cases", as: APPROVER },
];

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

    test("19-daily-limit", async ({ page }) => {
      await installMocks(page);
      await new TowerCase().install(page);
      const message = "Today's replays for visitors are used up. They start again at 00:00 UTC.";
      await page.route("**/api/tower/replay", (route) => route.fulfill({ status: 429, contentType: "application/json", body: JSON.stringify({ error: "limit", message }) }));
      await page.goto("/");
      await run(page);
      await expect(page.getByText(message)).toBeVisible();
      await shoot(page, "19-daily-limit", colorScheme);
    });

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

    // What a viewer really sees on a shared screen, from the button to the ticket, with nobody scrolling.
    test("v: the path on one screen", async ({ page }) => {
      await page.setViewportSize({ width: 1366, height: 768 });
      await installMocks(page, APPROVER);
      const tower = new TowerCase();
      await tower.install(page);
      await page.goto("/");
      const atWork = page.locator("[data-current=true]");
      const see = async (name: string, step?: string) => {
        if (step) await expect(atWork.getByRole("heading", { level: 3 })).toHaveText(step);
        await page.waitForTimeout(1200); // the view follows smoothly
        await page.screenshot({ path: path.join(OUT, `${name}-${colorScheme}.png`) });
        if (step) await expect(page.getByRole("heading", { level: 2, name: whole.title })).toBeInViewport({ ratio: 1 });
        if (step) await expect(atWork).toBeInViewport({ ratio: 1 });
      };
      await expect(page.getByRole("img", { name: /^How the work goes/ })).toBeInViewport({ ratio: 1 });
      await see("v-1-first-look");
      tower.appeared = 5;
      tower.at("investigate", {}, ["sales", "forecast", "documents", "relationships"]);
      await run(page);
      await see("v-2-four-agents-at-work", "Agents investigate");
      tower.at("review");
      await see("v-3-hand-off", "Forecast team's agent");
      tower.at("wait_for_person");
      await see("v-4-waits-for-a-person", "Propose one ticket");
      await page.getByRole("button", { name: "Edit" }).click();
      await see("v-5-edit", "Propose one ticket");
      await page.getByRole("button", { name: "Back" }).click();
      await page.getByRole("button", { name: "Approve" }).click();
      tower.at("close", { closed_as: "ticket_opened", decision: YES, ticket: JIRA });
      await see("v-6-ticket-opened", "Open the ticket");
    });
  });
}
