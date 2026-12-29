// The five-minute demo path on the control room, from the button to the ticket, against the fixtures.
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { cspViolations, installMocks } from "./mock";
import { JIRA, NOT_OPENED, TowerCase, whole } from "./tower_case";

async function noSeriousProblem(page: Page) {
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((each) => each.impact === "serious" || each.impact === "critical").map((each) => each.id)).toEqual([]);
}

test("press the button, follow the board, approve with an edit, see the ticket", async ({ page }) => {
  test.slow(); // the page looks at its own pace, a few seconds at a time
  await installMocks(page, { signedIn: { approver: true } });
  const tower = new TowerCase();
  await tower.install(page);
  await page.goto("/");

  await page.getByRole("button", { name: "Run tonight's close" }).click();
  await expect(page.getByText(/^Code is comparing June 2013/)).toBeVisible();

  tower.appeared = 2;
  const openCase = page.getByRole("region", { name: "The open case" });
  await expect(openCase.getByRole("heading", { level: 2, name: whole.title })).toBeVisible();
  const cards = page.getByRole("list", { name: "Cases" }).getByRole("button");
  await expect(cards).toHaveCount(2);
  tower.appeared = 5;
  await expect(cards).toHaveCount(5, { timeout: 10_000 }); // the list is read every five seconds

  tower.at("investigate", {}, ["sales", "forecast", "documents"]);
  await expect(openCase.getByText(/^3 agents are working at the same time/)).toBeVisible();
  tower.at("investigate");
  await expect(page.getByTestId("code-check")).toHaveAttribute("data-state", "active");
  tower.at("review");
  await expect(openCase.getByRole("region", { name: "Agents investigate" })).toContainText("By channel: Reseller -5,937");
  await expect(openCase.getByText("The forecast team's agent is checking its forecast.")).toBeVisible();
  tower.at("wait_for_person");
  await expect(openCase.getByRole("region", { name: "Forecast team's agent" })).toContainText("Watch this series");
  await noSeriousProblem(page);

  await page.getByRole("button", { name: "Edit" }).click();
  await expect(page.getByRole("textbox", { name: "Title" })).toBeFocused();
  await page.getByRole("textbox", { name: "Title" }).fill("Reseller sales fell in June 2013");
  await page.getByRole("radio", { name: "Wrong emphasis" }).check();
  await noSeriousProblem(page);
  await page.getByRole("button", { name: "Approve with these changes" }).click();
  await expect(openCase.getByText("The person said yes. The ticket tool is opening the ticket.")).toBeVisible();
  await expect(cards.first()).toContainText("Opening ticket");
  expect(tower.decisions).toEqual([{ decision: "edit", reason: "wrong_emphasis", edited_title: "Reseller sales fell in June 2013", edited_body: null }]);

  tower.at("close", { closed_as: "ticket_opened", decision: tower.one.decision, ticket: JIRA });
  await expect(page.getByRole("link", { name: /Open SCT-12 in Jira/ })).toHaveAttribute("href", JIRA.url);
  await expect(openCase.getByRole("region", { name: "Propose one ticket" }).getByText("Approved with changes")).toBeVisible();
  await expect(openCase.getByRole("region", { name: "How this case ran" })).toContainText("release-abc1234");
  await expect(cards.first()).toContainText("Ticket opened");
  await expect(page.getByRole("link", { name: /Quality$/ }).last()).toHaveAttribute("href", "/quality");
  await noSeriousProblem(page);
  expect(await cspViolations(page)).toEqual([]);
});

/** Opens the control room on a small shared screen and starts a run whose first case is being investigated. */
async function startOnASmallScreen(page: Page): Promise<TowerCase> {
  await page.setViewportSize({ width: 1366, height: 768 });
  await installMocks(page, { signedIn: { approver: true } });
  const tower = new TowerCase();
  tower.appeared = 5;
  tower.at("investigate", {}, ["sales"]);
  await tower.install(page);
  await page.goto("/");
  await page.getByRole("button", { name: "Run tonight's close" }).click();
  await expect(page.getByRole("region", { name: "Agents investigate" })).toBeInViewport({ ratio: 1 });
  await page.waitForTimeout(1000); // the smooth scroll has ended
  return tower;
}
const scrolled = (page: Page) => page.evaluate(() => Math.round(window.scrollY));

for (const width of [1280, 1366]) {
  test(`the header is one line at ${width}, for everybody`, async ({ page }) => {
    await page.setViewportSize({ width, height: 768 });
    await installMocks(page, { signedIn: { approver: true, name: "Bartholomew-Alexander" } });
    await page.goto("/");
    await expect(page.getByText("Approver", { exact: true })).toBeVisible();
    const middle = async (name: string) => {
      const box = (await page.locator("header").first().getByText(name, { exact: true }).boundingBox())!;
      return box.y + box.height / 2;
    };
    const brand = await middle("Sales Control Tower");
    for (const name of ["Control room", "Operations", "Ask", "Approver", "Sign out"]) expect(Math.abs((await middle(name)) - brand)).toBeLessThan(6);
    for (const link of await page.getByRole("navigation", { name: "Main" }).getByRole("link").all()) await expect(link).toBeInViewport({ ratio: 0.99 }); // none is scrolled away
  });
}

test("on a narrow window, where the header is taller, the case's title stays under it", async ({ page }) => {
  await installMocks(page, { signedIn: { approver: true } });
  const tower = new TowerCase();
  tower.appeared = 5;
  tower.at("wait_for_person");
  await tower.install(page);
  await page.setViewportSize({ width: 1000, height: 900 });
  await page.goto("/");
  await page.getByRole("button", { name: "Run tonight's close" }).click();
  await expect(page.getByRole("button", { name: "Approve" })).toBeInViewport({ ratio: 1 });
  await page.waitForTimeout(1000); // the smooth scroll has ended
  const [title, header] = await Promise.all([page.getByRole("heading", { level: 2, name: whole.title }).boundingBox(), page.locator("header").first().boundingBox()]);
  expect(title!.y).toBeGreaterThanOrEqual(header!.height - 0.5); // a page scrolls by whole pixels, and heights have fractions
});

test("the view follows the work, and keeps still after a person has scrolled", async ({ page }) => {
  const tower = await startOnASmallScreen(page);
  tower.at("wait_for_person");
  await expect(page.getByRole("button", { name: "Approve" })).toBeInViewport({ ratio: 1 }); // the folded step is in view before
  await expect(page.getByRole("region", { name: "Propose one ticket" })).toBeInViewport({ ratio: 1 });
  await page.waitForTimeout(1000);
  await page.mouse.move(600, 400);
  await page.mouse.wheel(0, -2000);
  await expect.poll(() => scrolled(page)).toBe(0);
  await page.getByRole("button", { name: "Approve" }).evaluate((button: HTMLButtonElement) => button.click());
  await expect(page.getByText("The person said yes. The ticket tool is opening the ticket.")).toHaveCount(1);
  await page.waitForTimeout(1000);
  expect(await scrolled(page)).toBe(0);
});

test("a step opened by hand does not move the page", async ({ page }) => {
  const tower = await startOnASmallScreen(page);
  tower.at("wait_for_person");
  await expect(page.getByRole("button", { name: "Approve" })).toBeInViewport({ ratio: 1 });
  await page.waitForTimeout(1000);
  const before = await scrolled(page);
  await page.getByRole("button", { name: "Show: Agents investigate" }).click();
  await expect(page.getByRole("list", { name: "The specialist agents" })).toBeVisible();
  await page.waitForTimeout(1000);
  expect(await scrolled(page)).toBe(before);
});

test("with reduced motion the page jumps once, when the case opens, and never again", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  const tower = await startOnASmallScreen(page);
  const before = await scrolled(page);
  expect(before).toBeGreaterThan(0);
  tower.at("wait_for_person");
  await expect(page.getByRole("button", { name: "Approve" })).toHaveCount(1);
  await page.waitForTimeout(1000);
  expect(await scrolled(page)).toBe(before);
});

test("a ticket that could not be opened keeps the yes, and the approver sends it again", async ({ page }) => {
  await installMocks(page, { signedIn: { approver: true } });
  const tower = new TowerCase();
  tower.ticketFailed(3);
  await tower.install(page);
  await page.goto(`/cases/${whole.id}`);
  await expect(page.getByText(NOT_OPENED)).toBeVisible();
  await noSeriousProblem(page);
  await page.getByRole("button", { name: "Send the yes again" }).click();
  await expect(page.getByText("The person said yes. The ticket tool is opening the ticket.")).toBeVisible();
  expect(tower.decisions).toEqual([{ decision: "approve", reason: null, edited_title: null, edited_body: null }]);
  tower.at("close", { closed_as: "ticket_opened", decision: tower.one.decision, ticket: JIRA });
  await expect(page.getByRole("link", { name: /Open SCT-12 in Jira/ })).toBeVisible();
});

test("a visitor can follow a case and cannot decide it", async ({ page }) => {
  await installMocks(page);
  const tower = new TowerCase();
  tower.at("wait_for_person");
  await tower.install(page);
  await page.goto(`/cases/${whole.id}`);
  await expect(page.getByRole("button", { name: "Approve" })).toBeDisabled();
  await expect(page.getByText(/^Only a signed-in approver can decide/)).toBeVisible();
});

test("the open case fits a phone", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 800 });
  await installMocks(page, { signedIn: { approver: true } });
  const tower = new TowerCase();
  tower.at("wait_for_person");
  await tower.install(page);
  await page.goto(`/cases/${whole.id}`);
  await expect(page.getByRole("button", { name: "Approve" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
});
