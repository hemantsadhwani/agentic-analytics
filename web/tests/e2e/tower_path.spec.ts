// The five-minute demo path on the control room, from the button to the ticket, against the fixtures.
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { cspViolations, installMocks } from "./mock";
import { JIRA, TowerCase, whole } from "./tower_case";

async function noSeriousProblem(page: Page) {
  const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
  expect(found.violations.filter((each) => each.impact === "serious" || each.impact === "critical").map((each) => each.id)).toEqual([]);
}

test("press the button, follow the board, approve with an edit, see the ticket", async ({ page }) => {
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
  await expect(cards).toHaveCount(5);

  tower.at("investigate", {}, ["sales", "forecast", "documents", "relationships"]);
  await expect(openCase.getByText(/^4 agents are working at the same time/)).toBeVisible();
  tower.at("investigate");
  await expect(page.getByTestId("code-check")).toHaveAttribute("data-state", "active");
  tower.at("review");
  await expect(openCase.getByRole("group", { name: "The finding" })).toContainText("The Reseller channel fell by 5,937 units");
  await expect(openCase.getByText("The forecast team's agent is checking its forecast.")).toBeVisible();
  tower.at("wait_for_person");
  await expect(openCase.getByRole("group", { name: "The forecast team" })).toContainText("Watch this series");
  await noSeriousProblem(page);

  await page.getByRole("button", { name: "Edit" }).click();
  await expect(page.getByRole("textbox", { name: "Title" })).toBeFocused();
  await page.getByRole("textbox", { name: "Title" }).fill("Reseller sales fell in June 2013");
  await page.getByRole("radio", { name: "Wrong emphasis" }).check();
  await noSeriousProblem(page);
  await page.getByRole("button", { name: "Approve with these changes" }).click();
  await expect(openCase.getByText("The person said yes. The ticket tool is opening the ticket.")).toBeVisible();
  expect(tower.decisions).toEqual([{ decision: "edit", reason: "wrong_emphasis", edited_title: "Reseller sales fell in June 2013", edited_body: null }]);

  tower.at("close", { closed_as: "ticket_opened", decision: tower.one.decision, ticket: JIRA });
  await expect(page.getByRole("link", { name: /Open SCT-12 in Jira/ })).toHaveAttribute("href", JIRA.url);
  await expect(openCase.getByText("Approved with changes")).toBeVisible();
  await expect(openCase.getByRole("region", { name: "How this case ran" })).toContainText("release-abc1234");
  await expect(page.getByRole("link", { name: /Quality$/ }).last()).toHaveAttribute("href", "/quality");
  await noSeriousProblem(page);
  expect(await cspViolations(page)).toEqual([]);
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
