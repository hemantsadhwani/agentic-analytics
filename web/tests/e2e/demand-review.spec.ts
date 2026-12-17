// The demand-planning agent's panel on /investigate (ADR-0036), the built page with the API
// mocked: the June example shows a review the agent completed itself under the Forecast check;
// Ask, Run again and Approve call the right routes with the right bodies; no CSP violation; no
// serious axe finding.
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { AGENT_DONE_TEXT, Q_JUNE, agentCompletedReview, againReview, review, signedReview, submittedReview, waitingReview } from "../../src/fixtures/demandReview";
import { cspViolations, installMocks } from "./mock";

const card = (page: import("@playwright/test").Page) => page.getByRole("button", { name: new RegExp("^" + Q_JUNE.replace(/\?/g, "\\?")) });

test.describe("demand review panel (API mocked)", () => {
  test("the June example shows a review completed by the agent under the Forecast check", async ({ page }) => {
    const rec = await installMocks(page, { reviews: { lookup: agentCompletedReview } });
    await page.goto("/investigate");
    await card(page).click();
    const forecast = page.getByRole("article", { name: "Forecast against actual (total)" });
    const panel = forecast.getByRole("region", { name: "Demand-planning agent" });
    await expect(panel).toBeVisible();
    await expect(panel.getByText("A2A", { exact: true })).toBeVisible();
    await expect(panel.getByText("Watch this series")).toBeVisible();
    await expect(panel.locator("[data-step='Completed by the agent']")).toHaveAttribute("data-state", "done");
    await expect(panel.getByText("Completed by the agent. No sign-off was asked for.")).toBeVisible();
    await expect(panel.getByTestId("review-agent-says")).toContainText(AGENT_DONE_TEXT);
    await expect(panel.getByTestId("review-again")).toHaveCount(0); // signed out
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
    await expect(panel.locator("[data-step='Verdict']")).toHaveAttribute("data-state", "next");
    const ask = rec.reviews.find((c) => c.method === "POST")!;
    expect(ask).toMatchObject({ path: "/api/me/reviews", body: { series_id: "total", period: "2013-06" }, signedIn: true });
    expect(ask.body).not.toHaveProperty("again");
    expect(rec.reviews[0]!.path).toBe("/api/me/reviews?series_id=total&period=2013-06");
    expect(await cspViolations(page)).toEqual([]);
  });

  test("signed in: Run again posts again: true and the panel shows the new review", async ({ page }) => {
    const rec = await installMocks(page, { signedIn: { approver: false }, reviews: { lookup: agentCompletedReview, afterAsk: againReview } });
    await page.goto("/investigate?q=" + encodeURIComponent(Q_JUNE));
    const panel = page.getByRole("region", { name: "Demand-planning agent" });
    await expect(panel.getByText("The agent re-tests its models again; the earlier review stays in its records.")).toBeVisible();
    await panel.getByTestId("review-again").click();
    await expect(panel.locator("[data-step='Submitted']")).toHaveAttribute("data-state", "now");
    await expect(panel.getByTestId("review-again")).toHaveCount(0);
    const post = rec.reviews.filter((c) => c.method === "POST");
    expect(post).toEqual([{ method: "POST", path: "/api/me/reviews", body: { series_id: "total", period: "2013-06", again: true }, signedIn: true }]);
    expect(await cspViolations(page)).toEqual([]);
  });

  test("a demand planner approves: the decision goes to the review's own route", async ({ page }) => {
    const done = review({ ...signedReview, sign_off: { ...signedReview.sign_off!, by_you: true } });
    const rec = await installMocks(page, { signedIn: { approver: false }, reviews: { lookup: waitingReview, afterDecision: done } });
    await page.goto("/investigate?q=" + encodeURIComponent(Q_JUNE));
    const panel = page.getByRole("region", { name: "Demand-planning agent" });
    await expect(panel.locator("[data-step='Waiting for a demand planner']")).toHaveAttribute("data-state", "now");
    await expect(panel.getByText("A new run replaces this waiting review.")).toBeVisible();
    await panel.getByLabel("Your comment (optional)").fill("Agreed: raise it at the January review.");
    await panel.getByRole("button", { name: "Approve" }).click();
    await expect(panel.getByText("Approved by a demand planner on 17 Dec 2026 (you)")).toBeVisible();
    await expect(panel.locator("[data-step='Signed off']")).toHaveAttribute("data-state", "done");
    const post = rec.reviews.filter((c) => c.method === "POST");
    expect(post).toEqual([{ method: "POST", path: `/api/me/reviews/${waitingReview.id}/decision`, body: { decision: "approve", comment: "Agreed: raise it at the January review." }, signedIn: true }]);
  });

  test("not available (the feature is off): one lookup says so, and no panel is drawn", async ({ page }) => {
    const rec = await installMocks(page);
    await page.goto("/investigate?q=" + encodeURIComponent(Q_JUNE));
    await expect(page.getByRole("article", { name: "Forecast against actual (total)" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Demand-planning agent" })).toHaveCount(0);
    expect(rec.reviews.map((c) => `${c.method} ${c.path}`)).toEqual(["GET /api/reviews?series_id=total&period=2013-06"]);
  });
});
