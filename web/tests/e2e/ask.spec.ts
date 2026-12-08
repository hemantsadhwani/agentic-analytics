import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";
import { cspViolations, installMocks } from "./mock";

test.describe("Ask (public)", () => {
  test("happy path: steps, then a bar chart with its table twin; no CSP violation", async ({ page }) => {
    const rec = await installMocks(page);
    await page.goto("/");
    await expect(page.getByTestId("budget")).toContainText("Today: 9 of 300 questions used.");
    await page.getByLabel("Your question").fill("What were internet sales by product category in 2013?");
    await page.getByRole("button", { name: "Ask", exact: true }).click();
    const fig = page.getByRole("figure");
    await expect(fig.getByText("Internet sales (USD) by Product Category")).toBeVisible();
    await expect(fig.locator(".recharts-bar-rectangle")).toHaveCount(3);
    await expect(page.getByText("Answered", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Show table" }).click();
    await expect(page.getByRole("table")).toContainText("15,359,502.36");
    await page.getByRole("button", { name: "Steps it ran" }).or(page.getByText("Steps it ran")).click();
    await expect(page.getByText("Checking every number")).toBeVisible();
    expect(rec.agui).toHaveLength(1);
    expect(rec.agui[0]).toMatchObject({ state: {}, tools: [], context: [], forwardedProps: {} });
    expect(await cspViolations(page)).toEqual([]);
  });

  test("/?q= pre-fills the box and runs exactly as before", async ({ page }) => {
    const rec = await installMocks(page);
    const q = "What were internet sales by year?";
    await page.goto("/?q=" + encodeURIComponent(q));
    await expect(page.getByLabel("Your question")).toHaveValue(q);
    await expect(page.getByRole("figure").getByText("Internet sales (USD) by calendar year")).toBeVisible();
    expect(rec.agui).toHaveLength(1);
    expect((rec.agui[0]!.messages as { content: string }[])[0]!.content).toBe(q);
    expect(await cspViolations(page)).toEqual([]);
  });

  test("a refusal: plain notice, other ways to ask, the choice asks again", async ({ page }) => {
    const rec = await installMocks(page);
    await page.goto("/");
    await page.getByRole("button", { name: /A forecast that does not exist/ }).click();
    await expect(page.getByText("Forecasts are in units sold, not dollars.")).toBeVisible();
    await expect(page.getByText("You could ask instead:")).toBeVisible();
    await page.getByRole("button", { name: "units sold" }).click();
    await expect(page.getByLabel("Your question")).toHaveValue("What is the forecast for Bikes in Germany next quarter in units sold?");
    await expect.poll(() => rec.agui.length).toBe(2);
  });

  test("a limit (RUN_ERROR) is said plainly", async ({ page }) => {
    await installMocks(page, { runError: { message: "Today's budget is used up. The page pauses until midnight UTC.", code: "budget" } });
    await page.goto("/");
    await page.getByLabel("Your question").fill("What were sales in 2013?");
    await page.keyboard.press("Enter");
    await expect(page.getByText("Today's budget is used up. The page pauses until midnight UTC.")).toBeVisible();
    await expect(page.getByText("Budget", { exact: true })).toBeVisible();
  });

  test("keyboard only: Tab to the box, type, Enter, Tab to Show table, Enter", async ({ page }) => {
    await installMocks(page);
    await page.goto("/");
    for (let i = 0; i < 40; i++) {
      await page.keyboard.press("Tab");
      if (await page.evaluate(() => document.activeElement?.id === "q")) break;
    }
    expect(await page.evaluate(() => document.activeElement?.id)).toBe("q");
    await page.keyboard.type("What were internet sales by product category in 2013?");
    await page.keyboard.press("Enter");
    await expect(page.getByRole("figure")).toBeVisible();
    for (let i = 0; i < 40; i++) {
      await page.keyboard.press("Tab");
      if (await page.evaluate(() => document.activeElement?.textContent?.includes("Show table"))) break;
    }
    await page.keyboard.press("Enter");
    await expect(page.getByRole("table")).toContainText("668,241.53");
  });

  test("without /api/agui (404) the page falls back to /api/ask: text and rows, no chart", async ({ page }) => {
    const rec = await installMocks(page, { aguiMissing: true });
    await page.goto("/?q=" + encodeURIComponent("What were internet sales by product category in 2013?"));
    await expect(page.getByText(/Compatibility view/)).toBeVisible();
    await expect(page.getByRole("table")).toContainText("15,359,502.36");
    await expect(page.getByRole("figure")).toHaveCount(0);
    expect(rec.ask).toEqual([{ question: "What were internet sales by product category in 2013?" }]);
  });

  test("an unknown path shows Ask; /privacy.html is the unchanged static file", async ({ page, request }) => {
    await installMocks(page);
    await page.goto("/no/such/page");
    await expect(page.getByLabel("Your question")).toBeVisible();
    const res = await request.get("/privacy.html");
    expect(res.status()).toBe(200);
    const original = readFileSync(path.resolve(import.meta.dirname, "../../../infra/site/privacy.html"));
    expect(Buffer.compare(await res.body(), original)).toBe(0);
  });

  test("every chart form draws under the strict CSP with no violation", async ({ page }) => {
    await installMocks(page);
    for (const q of ["What were internet sales by product category in 2013?", "What were internet sales by year?", "Sales of the top five products in 2013 vs 2012?", "What were sales in Canada in 2013 vs 2012?", "What is the forecast for Bikes in Germany next quarter?"]) {
      await page.goto("/?q=" + encodeURIComponent(q));
      await expect(page.getByText("Answered", { exact: true })).toBeVisible();
      await page.waitForTimeout(200);
    }
    expect(await cspViolations(page)).toEqual([]);
  });
});
