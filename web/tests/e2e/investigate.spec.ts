import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { cspViolations, installMocks } from "./mock";

const Q = "Why did total sales fall in December 2013?";

async function seriousOrCritical(page: Page) {
  const r = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
  return r.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(" ")).slice(0, 3).join(" | ")}`);
}

test.describe("Investigate page (public, API mocked)", () => {
  test("the link at the foot shows signed out and opens the page; the Ask page has one quiet link, no chip row", async ({ page }) => {
    await installMocks(page);
    await page.goto("/ask");
    await expect(page.getByRole("group", { name: "Investigate" })).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Why did it change? Multi-agent investigations" })).toHaveAttribute("href", "/investigate");
    const nav = page.getByRole("navigation", { name: "More" });
    await nav.getByRole("link", { name: "Investigate", exact: true }).click();
    await expect(page).toHaveURL(/\/investigate$/);
    await expect(page.getByRole("heading", { level: 1 })).toContainText("Why did it change?");
    await expect(page.getByRole("region", { name: "The run board" })).toHaveAttribute("data-phase", "idle");
  });

  test("a deep link loads the page; a card runs the investigation: board, findings, no CSP violation", async ({ page }) => {
    const rec = await installMocks(page);
    await page.goto("/investigate");
    const board = page.getByRole("region", { name: "The run board" });
    await expect(board.getByText("The timeline of a run appears here.")).toBeVisible();
    await expect(board.getByText("– of 14")).toBeVisible();
    await page.getByRole("button", { name: new RegExp("^" + Q.replace(/\?/g, "\\?")) }).click();
    await expect(page.getByLabel("Your question")).toHaveValue(Q);

    await expect(board).toHaveAttribute("data-phase", "done");
    await expect(board.locator("[data-task-card]")).toHaveCount(5);
    await expect(board.locator("[data-task-card='t5']")).toHaveAttribute("data-state", "done");
    await expect(board.getByRole("region", { name: "Round 2 · after reading the findings" })).toBeVisible();
    await expect(board.locator("[data-agent-column='relationships']")).toHaveAttribute("data-state", "unused");
    await expect(board.getByText("4 tasks · planner · 1 follow-up")).toBeVisible();
    await expect(board.getByText("12 of 14")).toBeVisible();
    for (const n of ["Gate", "Measure", "Planner", "Checker", "Writer", "Run record"]) await expect(board.locator(`[data-node='${n}']`)).toHaveAttribute("data-state", "done");
    await expect(board.locator("[data-bar]")).toHaveCount(5);

    const answer = page.getByRole("article", { name: Q });
    await expect(answer.getByText("Answered", { exact: true })).toBeVisible();
    await expect(answer.getByRole("region", { name: "The plan" })).toHaveCount(0); // the board draws the plan
    await expect(answer.getByRole("note", { name: "Data note" })).toBeVisible();
    const channel = answer.getByRole("article", { name: "Total sales by channel" });
    await expect(channel.getByText("Checked by code against its rows")).toBeVisible();

    // a done card takes you to its finding
    await board.locator("[data-task-card='t1']").getByRole("button").click();
    await expect(page.locator("[data-finding='t1']")).toBeFocused();

    expect(rec.agui).toHaveLength(1);
    expect(rec.agui[0]).toMatchObject({ forwardedProps: { progress: "1" } });
    expect(await cspViolations(page)).toEqual([]);
  });

  test("/investigate?q= pre-fills the box and asks once", async ({ page }) => {
    const rec = await installMocks(page);
    await page.goto("/investigate?q=" + encodeURIComponent(Q));
    await expect(page.getByLabel("Your question")).toHaveValue(Q);
    await expect(page.getByRole("region", { name: "The run board" })).toHaveAttribute("data-phase", "done");
    expect(rec.agui).toHaveLength(1);
  });

  test("a partial run: the board says it stopped at a limit; the answer names what did not finish", async ({ page }) => {
    await installMocks(page, { investigation: "partial" });
    await page.goto("/investigate?q=" + encodeURIComponent(Q));
    const board = page.getByRole("region", { name: "The run board" });
    await expect(board.getByRole("note")).toHaveText("Stopped at a limit. The answer names what did not finish.");
    await expect(board.locator("[data-task-card='t4']")).toHaveAttribute("data-state", "failed");
    await expect(board.getByText("4 tasks · standard plan")).toBeVisible();
    const answer = page.getByRole("article", { name: Q });
    await expect(answer.getByText(/Not finished, so not in the answer: Documents \(t4\)/)).toBeVisible();
    await expect(answer.getByText("Code wrote this answer from the rows; the model's wording did not pass the check.")).toBeVisible();
  });

  test("switched off in health: one plain line, cards disabled", async ({ page }) => {
    await installMocks(page, { investigateHealth: "off" });
    await page.goto("/investigate");
    await expect(page.getByText("Investigations are switched off right now.")).toBeVisible();
    await expect(page.getByRole("button", { name: new RegExp("^" + Q.replace(/\?/g, "\\?")) })).toBeDisabled();
  });

  test("an older service without caps: plain counts", async ({ page }) => {
    await installMocks(page, { investigateHealth: "absent" });
    await page.goto("/investigate?q=" + encodeURIComponent(Q));
    const board = page.getByRole("region", { name: "The run board" });
    await expect(board).toHaveAttribute("data-phase", "done");
    await expect(board.locator("[data-meter='Model calls']")).toContainText("12");
    await expect(board.getByRole("meter")).toHaveCount(0);
  });

  for (const width of [1280, 390]) {
    test(`at ${width} px nothing overflows sideways, before and after a run`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await installMocks(page);
      await page.goto("/investigate");
      const overflow = () => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      await expect(page.getByRole("region", { name: "The run board" })).toBeVisible();
      expect(await overflow()).toBeLessThanOrEqual(0);
      await page.getByRole("button", { name: new RegExp("^" + Q.replace(/\?/g, "\\?")) }).click();
      await expect(page.getByRole("region", { name: "The run board" })).toHaveAttribute("data-phase", "done");
      await expect(page.locator("[data-bar]")).toHaveCount(5);
      expect(await overflow()).toBeLessThanOrEqual(0);
    });
  }

  for (const scheme of ["light", "dark"] as const) {
    test(`axe, ${scheme}: the page idle, then a finished investigation with a finding's table open`, async ({ page }) => {
      // reduced motion: axe reads colours, not a card halfway through its fade-in
      await page.emulateMedia({ colorScheme: scheme, reducedMotion: "reduce" });
      await installMocks(page, { investigation: "partial" });
      await page.goto("/investigate");
      await expect(page.getByRole("region", { name: "The run board" })).toBeVisible();
      expect(await seriousOrCritical(page)).toEqual([]);
      await page.goto("/investigate?q=" + encodeURIComponent(Q));
      const channel = page.getByRole("article", { name: "Total sales by channel" });
      await channel.getByRole("button", { name: "Show table" }).click();
      expect(await seriousOrCritical(page)).toEqual([]);
    });
  }
});

test.describe("Investigate on the Ask page (API mocked)", () => {
  test("a why-question asked on Ask still runs the investigation there, plan included", async ({ page }) => {
    await installMocks(page);
    await page.goto("/ask?q=" + encodeURIComponent(Q));
    const answer = page.getByRole("article", { name: Q });
    await expect(answer.getByRole("region", { name: "The plan" })).toBeVisible();
    await expect(answer.locator("[data-task]")).toHaveCount(5);
  });
});

test.describe("Investigate (signed-in chat)", () => {
  test("the same three chips fill the box; asking draws the plan in the thread", async ({ page }) => {
    const rec = await installMocks(page, { signedIn: { approver: false } });
    await page.goto("/chat");
    const group = page.getByRole("group", { name: "Investigate" });
    await expect(group.getByRole("button")).toHaveCount(3);
    await group.getByRole("button", { name: "Why did total units fall in June 2013?" }).click();
    await expect(page.getByLabel("Your question")).toHaveValue("Why did total units fall in June 2013?");
    await page.getByRole("button", { name: "Ask" }).click();
    await expect(page.getByRole("region", { name: "The plan" })).toBeVisible();
    expect(rec.meAgui[0]).toMatchObject({ forwardedProps: { progress: "1" } });
  });
});
