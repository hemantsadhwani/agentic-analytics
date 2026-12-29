import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { installMocks } from "./mock";

const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

async function seriousOrCritical(page: Page) {
  const r = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  return r.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(" ")).slice(0, 3).join(" | ")}`);
}

for (const scheme of ["light", "dark"] as const) {
  test.describe(`axe, ${scheme}`, () => {
    test.use({ colorScheme: scheme });

    test("Ask with a two-period answer, its table and the working open", async ({ page }) => {
      await installMocks(page);
      await page.goto("/ask?q=" + encodeURIComponent("Sales of the top five products in 2013 vs 2012?"));
      await expect(page.getByRole("figure")).toBeVisible();
      await page.getByRole("button", { name: "Show table" }).click();
      await page.getByRole("button", { name: "Show the work" }).click();
      await page.getByRole("button", { name: /^Agent workflow/ }).click();
      expect(await seriousOrCritical(page)).toEqual([]);
    });

    test("Ask with a refusal and a forecast band", async ({ page }) => {
      await installMocks(page);
      await page.goto("/ask?q=" + encodeURIComponent("What is the forecast for Mountain Bikes next quarter?"));
      await expect(page.getByText("You could ask instead:")).toBeVisible();
      expect(await seriousOrCritical(page)).toEqual([]);
      await page.goto("/ask?q=" + encodeURIComponent("What is the forecast for Bikes in Germany next quarter?"));
      await expect(page.getByRole("figure")).toBeVisible();
      expect(await seriousOrCritical(page)).toEqual([]);
    });

    test("My chat (signed in) with a live answer", async ({ page }) => {
      await installMocks(page, { signedIn: { approver: false } });
      await page.goto("/chat");
      await page.getByRole("button", { name: "Internet sales in Canada · 2 turns" }).click();
      await page.getByLabel("Your question").fill("What were sales in Canada in 2013 vs 2012?");
      await page.getByRole("button", { name: "Ask" }).click();
      await expect(page.getByText("Up +$862,988.86")).toBeVisible();
      expect(await seriousOrCritical(page)).toEqual([]);
    });

    test("Reports (signed in, approver) with one run open at the gate", async ({ page }) => {
      await installMocks(page, { signedIn: { approver: true } });
      await page.goto("/reports/rep-1");
      await expect(page.getByRole("button", { name: "Approve and publish" })).toBeVisible();
      expect(await seriousOrCritical(page)).toEqual([]);
    });

    test("Reports, signed out", async ({ page }) => {
      await installMocks(page);
      await page.goto("/reports");
      await expect(page.getByRole("heading", { name: "Reports" })).toBeVisible();
      expect(await seriousOrCritical(page)).toEqual([]);
    });
  });
}
