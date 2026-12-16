// The demand-planning agent's panel on /investigate (ADR-0036), the built page with the API
// mocked: the June example shows a completed review under the Forecast check; Ask and Approve
// call the right routes with the right bodies; no CSP violation; no serious axe finding.
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { Q_JUNE, completedReview, review, submittedReview, waitingReview } from "../../src/fixtures/demandReview";
import { cspViolations, installMocks } from "./mock";

const card = (page: import("@playwright/test").Page) => page.getByRole("button", { name: new RegExp("^" + Q_JUNE.replace(/\?/g, "\\?")) });

test.describe("demand review panel (API mocked)", () => {
  test("the June example shows a completed review under the Forecast check", async ({ page }) => {
    const rec = await installMocks(page, { reviews: { lookup: completedReview } });
    await page.goto("/investigate");
    await card(page).click();
    const forecast = page.getByRole("article", { name: "Forecast against actual (total)" });
    const panel = forecast.getByRole("region", { name: "Demand-planning agent" });
    await expect(panel).toBeVisible();
    await expect(panel.getByText("A2A", { exact: true })).toBeVisible();
    await expect(panel.getByText("Watch this series")).toBeVisible();
    await expect(panel.getByText("Approved by a demand planner on 17 Dec 2026")).toBeVisible();
    await expect(panel.locator("[data-model]").first()).toHaveAttribute("data-model", "auto_arima");
    await expect(panel.getByRole("link", { name: /agent card/ })).toHaveAttribute("rel", "noopener noreferrer");
    await expect(page.getByRole("region", { name: "Demand-planning agent" })).toHaveCount(1);
    expect(rec.reviews.map((c) => `${c.method} ${c.path}`)).toContain("GET /api/reviews?series_id=total&period=2013-06");
    expect(rec.reviews.every((c) => !c.signedIn)).toBe(true);
    expect(await cspViolations(page)).toEqual([]);
    const axe = await new AxeBuilder({ page }).include("[data-testid='demand-review']").withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
    expect(axe.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
  });

  test("signed in: Ask for a review posts the series and month to /api/me/reviews", async ({ page }) => {
    const rec = await installMocks(page, { signedIn: { approver: false }, reviews: { lookup: null, afterAsk: submittedReview } });
    await page.goto("/investigate?q=" + encodeURIComponent(Q_JUNE));
    const panel = page.getByRole("region", { name: "Demand-planning agent" });
    await expect(panel.getByText("June 2013 was outside the forecast band. This agent can re-test its models for this series.")).toBeVisible();
    await panel.getByRole("button", { name: "Ask for a review" }).click();
    await expect(panel.locator("[data-step='Submitted']")).toHaveAttribute("data-state", "now");
    const ask = rec.reviews.find((c) => c.method === "POST")!;
    expect(ask).toMatchObject({ path: "/api/me/reviews", body: { series_id: "total", period: "2013-06" }, signedIn: true });
    expect(rec.reviews[0]!.path).toBe("/api/me/reviews?series_id=total&period=2013-06");
    expect(await cspViolations(page)).toEqual([]);
  });

  test("a demand planner approves: the decision goes to the review's own route", async ({ page }) => {
    const done = review({ ...completedReview, sign_off: { ...completedReview.sign_off!, by_you: true } });
    const rec = await installMocks(page, { signedIn: { approver: false }, reviews: { lookup: waitingReview, afterDecision: done } });
    await page.goto("/investigate?q=" + encodeURIComponent(Q_JUNE));
    const panel = page.getByRole("region", { name: "Demand-planning agent" });
    await panel.getByLabel("Your comment (optional)").fill("Agreed: watch July.");
    await panel.getByRole("button", { name: "Approve" }).click();
    await expect(panel.getByText("Approved by a demand planner on 17 Dec 2026 (you)")).toBeVisible();
    const post = rec.reviews.filter((c) => c.method === "POST");
    expect(post).toEqual([{ method: "POST", path: `/api/me/reviews/${waitingReview.id}/decision`, body: { decision: "approve", comment: "Agreed: watch July." }, signedIn: true }]);
  });

  test("not available (the feature is off): one lookup says so, and no panel is drawn", async ({ page }) => {
    const rec = await installMocks(page);
    await page.goto("/investigate?q=" + encodeURIComponent(Q_JUNE));
    await expect(page.getByRole("article", { name: "Forecast against actual (total)" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Demand-planning agent" })).toHaveCount(0);
    expect(rec.reviews.map((c) => `${c.method} ${c.path}`)).toEqual(["GET /api/reviews?series_id=total&period=2013-06"]);
  });
});
