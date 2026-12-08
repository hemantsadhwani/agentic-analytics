// Screenshots of Ask for a person to look at (light mode). Written to web/screenshots/,
// which Playwright does not wipe between runs (test-results/ is).
import path from "node:path";
import { expect, test } from "@playwright/test";
import { installMocks } from "./mock";

const OUT = path.resolve(import.meta.dirname, "../../screenshots");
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
    await page.goto("/?q=" + encodeURIComponent(q));
    const answer = page.getByRole("region", { name: "Answer" });
    await expect(answer.getByRole("article")).toBeVisible();
    if (await page.getByRole("figure").count()) await expect(page.locator(".recharts-surface").first()).toBeVisible();
    await page.waitForTimeout(300);
    await answer.screenshot({ path: path.join(OUT, `${name}.png`) });
  });
}
