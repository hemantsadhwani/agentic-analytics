import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page, type Route } from "@playwright/test";
import { opsBody, opsTraces } from "../../src/fixtures/trace";
import { cspViolations, installMocks } from "./mock";

const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

async function mockOps(page: Page) {
  await page.route("**/api/ops", (r) => json(r, opsBody));
  await page.route(/\/api\/ops\/trace\/[^/]+$/, (r) => {
    const key = decodeURIComponent(new URL(r.request().url()).pathname.split("/").pop() ?? "");
    const t = opsTraces[key];
    return t ? json(r, t) : json(r, { error: "not_found", message: "No such trace." }, 404);
  });
}

async function seriousOrCritical(page: Page) {
  const r = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
  return r.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(" ")).slice(0, 3).join(" | ")}`);
}

test.describe("Operations page (public, API mocked)", () => {
  test("the nav opens it; a row opens its trace waterfall; no CSP violation, no serious axe finding", async ({ page }) => {
    await installMocks(page);
    await mockOps(page);
    await page.goto("/");
    await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Operations", exact: true }).click();
    await expect(page).toHaveURL(/\/ops$/);
    await expect(page.getByRole("heading", { level: 1 })).toContainText("Operations · live from this deployment");
    await expect(page.getByRole("region", { name: "Totals" })).toContainText("42");

    const slowest = page.getByRole("table", { name: "Slowest answers" });
    await slowest.getByRole("button", { name: "Show the trace of the Investigation answer at 17 Dec, 09:15 UTC" }).click();
    const waterfall = page.getByRole("table", { name: "Trace waterfall" });
    await expect(waterfall.locator("tbody tr")).toHaveCount(17);
    await expect(waterfall.locator("tr[data-error='true']")).toHaveCount(1);
    // the bars are placed by the page's own CSSOM writes, which the strict CSP allows
    const left = await waterfall.locator("tr[data-span='agent'] [data-bar]").first().evaluate((el) => (el as HTMLElement).style.left);
    expect(left).toMatch(/%$/);
    expect(await cspViolations(page)).toEqual([]);
    expect(await seriousOrCritical(page)).toEqual([]);
  });

  test("a deep link loads the page; available: false says why", async ({ page }) => {
    await installMocks(page);
    await page.route("**/api/ops", (r) => json(r, { available: false, reason: "No state store here.", window_hours: 24, updated_at: "2026-12-17T10:00:00Z" }));
    await page.goto("/ops");
    await expect(page.getByText("No state store here.")).toBeVisible();
    await expect(page.getByText("Alerts and the full operator dashboard live in Amazon CloudWatch.")).toBeVisible();
  });
});
