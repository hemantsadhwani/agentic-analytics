import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { cspViolations, installMocks } from "./mock";

const Q = "Why did total sales fall in December 2013?";

test.describe("Investigate (public Ask page, API mocked)", () => {
  test("one chip: the plan, the data note above the findings, each finding checked, the steps per agent", async ({ page }) => {
    const rec = await installMocks(page);
    await page.goto("/");
    const group = page.getByRole("group", { name: "Investigate" });
    await expect(group.getByRole("button")).toHaveCount(3);
    await group.getByRole("button", { name: Q }).click();
    await expect(page.getByLabel("Your question")).toHaveValue(Q);

    const answer = page.getByRole("article", { name: Q });
    await expect(answer.getByText("Answered", { exact: true })).toBeVisible();
    await expect(answer.getByText(/^Data gap: reseller data ends on 2013-11-29/)).toBeVisible();
    const plan = answer.getByRole("region", { name: "The plan" });
    await expect(plan.getByTestId("plan-by")).toHaveText("Plan by the planner");
    await expect(plan.locator("[data-task]")).toHaveCount(4);
    await expect(plan.locator("[data-task='t4']").getByText("Follow-up")).toBeVisible();
    // the data note is drawn before the plan and the findings
    const note = answer.getByRole("note", { name: "Data note" });
    await expect(note).toBeVisible();
    const noteY = (await note.boundingBox())!.y;
    expect(noteY).toBeLessThan((await plan.boundingBox())!.y);
    const channel = answer.getByRole("article", { name: "Total sales by channel" });
    await expect(channel.getByText("Checked by code against its rows")).toBeVisible();
    await channel.getByRole("button", { name: "Show table" }).click();
    await expect(channel.getByRole("table")).toContainText("3,416,234.85");

    await answer.getByText("Steps it ran").click();
    await expect(answer.locator("[data-agent='r-1:t1']")).toContainText("Sales analyst");
    await expect(answer.getByText("At the same time:")).toBeVisible();

    expect(rec.agui).toHaveLength(1);
    expect(rec.agui[0]).toMatchObject({ forwardedProps: { progress: "1" } });
    expect(await cspViolations(page)).toEqual([]);
  });

  test("a partial run says what did not finish, and that code wrote the answer", async ({ page }) => {
    await installMocks(page, { investigation: "partial" });
    await page.goto("/?q=" + encodeURIComponent(Q));
    const answer = page.getByRole("article", { name: Q });
    await expect(answer.getByText("Partly done")).toBeVisible();
    await expect(answer.getByTestId("plan-by")).toHaveText(/Standard plan/);
    await expect(answer.locator("[data-task='t3']")).toHaveAttribute("data-status", "failed");
    await expect(answer.getByText("Limit reached")).toBeVisible();
    await expect(answer.getByText(/Not finished, so not in the answer: Documents \(t3\)/)).toBeVisible();
    await expect(answer.getByText("Code wrote this answer from the rows; the model's wording did not pass the check.")).toBeVisible();
  });

  test("at phone width nothing overflows sideways", async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 800 });
    await installMocks(page);
    await page.goto("/?q=" + encodeURIComponent(Q));
    await expect(page.getByRole("region", { name: "The plan" })).toBeVisible();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(0);
  });

  for (const scheme of ["light", "dark"] as const) {
    test(`axe, ${scheme}: an investigation answer with a finding's table open`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await installMocks(page, { investigation: "partial" });
      await page.goto("/?q=" + encodeURIComponent(Q));
      const channel = page.getByRole("article", { name: "Total sales by channel" });
      await channel.getByRole("button", { name: "Show table" }).click();
      const r = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
      const bad = r.violations
        .filter((v) => v.impact === "serious" || v.impact === "critical")
        .map((v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(" ")).slice(0, 3).join(" | ")}`);
      expect(bad).toEqual([]);
    });
  }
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
