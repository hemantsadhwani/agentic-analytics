// The control tower's screens in the real build, under the strict CSP, with the API mocked.
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { cspViolations, installMocks, tower } from "./mock";

const waiting = tower("cases_by_step").wait_for_person as { id: string; title: string };
const SCREENS = [
  ["/", "Control room"],
  ["/cases", "Cases"],
  [`/cases/${waiting.id}`, waiting.title],
  ["/approvals", "Approvals"],
  ["/agents", "Agents"],
  ["/quality", "Quality"],
] as const;

for (const colorScheme of ["light", "dark"] as const) {
  test.describe(`the tower's screens, ${colorScheme}`, () => {
    test.use({ colorScheme });
    for (const [path, title] of SCREENS) {
      test(`${path} opens by its address and passes axe`, async ({ page }) => {
        await installMocks(page, { signedIn: { approver: true } });
        await page.goto(path);
        await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
        await expect(page.getByText(/^Loading/)).toHaveCount(0);
        // The cards fade in; a half-faded text has too little contrast for a moment.
        await page.locator(".board-in").evaluateAll((cards) => Promise.all(cards.flatMap((card) => card.getAnimations().map((fade) => fade.finished))));
        const found = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
        expect(found.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
        expect(await cspViolations(page)).toEqual([]);
      });
    }
  });
}

test("the page fits a phone", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 800 });
  await installMocks(page);
  await page.goto("/");
  await expect(page.getByText("Approvals waiting")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
});

test("an old link with a question opens Ask and asks it once", async ({ page }) => {
  const rec = await installMocks(page);
  await page.goto("/?q=" + encodeURIComponent("What were internet sales by year?"));
  await expect(page).toHaveURL(/\/ask\?q=/);
  await expect(page.getByRole("figure")).toBeVisible();
  expect(rec.agui).toHaveLength(1);
});
