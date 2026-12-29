// Screenshots of Ask for a person to look at (light mode). Written to web/screenshots/,
// which Playwright does not wipe between runs (test-results/ is).
import path from "node:path";
import { expect, test } from "@playwright/test";
import { installMocks } from "./mock";
import { pictureFolder } from "./wide_font";

const CASES = [
  ["ask-bars", "What were internet sales by product category in 2013?"],
  ["ask-compare", "Sales of the top five products in 2013 vs 2012?"],
  ["ask-compare-tile", "What were sales in Canada in 2013 vs 2012?"],
  ["ask-line", "What were internet sales by year?"],
  ["ask-refusal", "What is the forecast for Mountain Bikes next quarter?"],
  ["ask-forecast-band", "What is the forecast for Bikes in Germany next quarter?"],
] as const;

test.use({ colorScheme: "light", viewport: { width: 1280, height: 900 } });

for (const [name, q] of CASES) {
  test(`screenshot ${name}`, async ({ page }) => {
    await installMocks(page);
    await page.goto("/ask?q=" + encodeURIComponent(q));
    const answer = page.getByRole("region", { name: "Answer" });
    await expect(answer.getByRole("article")).toBeVisible();
    if (await page.getByRole("figure").count()) await expect(page.locator(".recharts-surface").first()).toBeVisible();
    await page.waitForTimeout(300);
    await answer.screenshot({ path: path.join(pictureFolder("."), `${name}.png`) });
  });
}

// An investigation (ADR-0035): the full answer, and a phone-width view of the plan.
for (const [name, opt, width] of [
  ["ask-investigation", {}, 1280],
  ["ask-investigation-partial", { investigation: "partial" as const }, 1280],
  ["ask-investigation-phone", {}, 390],
] as const) {
  test(`screenshot ${name}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await installMocks(page, opt);
    await page.goto("/ask?q=" + encodeURIComponent("Why did total sales fall in December 2013?"));
    const answer = page.getByRole("region", { name: "Answer" });
    await expect(answer.getByRole("region", { name: "The plan" })).toBeVisible();
    await page.waitForTimeout(300);
    await answer.screenshot({ path: path.join(pictureFolder("."), `${name}.png`) });
  });
}

// The Investigate page's run board (ADR-0035): idle and finished, light and dark, and a phone.
for (const [name, scheme, width, q] of [
  ["investigate-idle", "light", 1280, ""],
  ["investigate-done", "light", 1280, "Why did total sales fall in December 2013?"],
  ["investigate-done-dark", "dark", 1280, "Why did total sales fall in December 2013?"],
  ["investigate-phone", "light", 390, "Why did total sales fall in December 2013?"],
] as const) {
  test(`screenshot ${name}`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width, height: 900 });
    await installMocks(page);
    await page.goto("/investigate" + (q ? "?q=" + encodeURIComponent(q) : ""));
    const board = page.getByRole("region", { name: "The run board" });
    await expect(board).toHaveAttribute("data-phase", q ? "done" : "idle");
    await page.waitForTimeout(400);
    await board.screenshot({ path: path.join(pictureFolder("."), `${name}.png`) });
  });
}
