import { expect, test } from "@playwright/test";
import { cspViolations, installMocks } from "./mock";

test.describe("signed in (token seeded in sessionStorage, API mocked)", () => {
  test("my chat: open a thread, its past turns as text, a follow-up continues the server thread", async ({ page }) => {
    const rec = await installMocks(page, { signedIn: { approver: false } });
    await page.goto("/chat");
    await expect(page.getByRole("heading", { name: /Good (morning|afternoon|evening), tester/ })).toBeVisible();
    await expect(page.getByTestId("memory")).toContainText("MB38 = Mountain-200 Black, 38");
    await page.getByRole("button", { name: "Internet sales in Canada · 2 turns" }).click();
    await expect(page.getByText("Internet sales in France were $2,000.00 in 2013.")).toBeVisible();
    await expect(page.getByText("Read as: What were internet sales in France in 2013?")).toBeVisible();
    await page.getByRole("button", { name: "Remember a term" }).click();
    await expect(page.getByLabel("Your question")).toHaveValue("remember that MB38 means Mountain-200 Black, 38");
    await page.getByLabel("Your question").fill("and by product category?");
    await page.getByRole("button", { name: "Ask" }).click();
    await expect(page.getByRole("figure")).toBeVisible();
    expect(rec.meAgui[0]).toMatchObject({ forwardedProps: { thread: "th-1" } });
    expect(await cspViolations(page)).toEqual([]);
  });

  test("reports: start a run (202), it polls until the gate, the page sits in a sandboxed frame", async ({ page }) => {
    await installMocks(page, { signedIn: { approver: true }, reportStatus: ["queued", "paused"] });
    await page.goto("/reports");
    await expect(page.getByRole("cell", { name: "rep-1" })).toBeVisible();
    await expect(page.getByText("Waiting for an approver").first()).toBeVisible();
    await page.getByRole("button", { name: "Start a report run" }).click();
    await expect(page).toHaveURL(/\/reports\/rep-2$/);
    await expect(page.getByText("Checking again in 5 seconds…")).toBeVisible();
    await expect(page.getByRole("button", { name: "Approve and publish" })).toBeVisible({ timeout: 12_000 });
    const frame = page.locator("iframe[title='Report page']");
    await expect(frame).toHaveAttribute("sandbox", "allow-scripts");
    await expect(page.frameLocator("iframe[title='Report page']").getByRole("heading", { name: "Monthly business review" })).toBeVisible();
    await expect(page.getByText("7 sections · 52 numbers checked · 0 unverified · 8 model calls · $0.0041")).toBeVisible();
  });

  test("the four-eyes refusal from the server is shown at the gate", async ({ page }) => {
    const rec = await installMocks(page, {
      signedIn: { approver: true },
      decision: { status: 403, body: { error: "forbidden", message: "You started this run, so you cannot approve it (four-eyes rule)." } },
    });
    await page.goto("/reports/rep-1");
    await page.getByLabel("A note for the audit").fill("looks right");
    await page.getByRole("button", { name: "Approve and publish" }).click();
    await expect(page.getByRole("alert")).toHaveText("You started this run, so you cannot approve it (four-eyes rule).");
    expect(rec.decisions).toEqual([{ decision: "approve", note: "looks right" }]);
  });

  test("a non-approver sees no gate buttons", async ({ page }) => {
    await installMocks(page, { signedIn: { approver: false } });
    await page.goto("/reports/rep-1");
    await expect(page.getByText("Only an approver can publish or reject this report.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Approve and publish" })).toHaveCount(0);
  });

  test("signed out, /chat asks you to sign in (Google and test account)", async ({ page }) => {
    await installMocks(page);
    await page.goto("/chat");
    await expect(page.getByRole("heading", { name: "Your chat" })).toBeVisible();
    await expect(page.getByRole("button", { name: /Continue with Google/ }).first()).toBeVisible();
  });

  test("sign-in goes to Cognito with code + PKCE and returns to the site root", async ({ page }) => {
    await installMocks(page);
    await page.route("https://aref-test.auth.ap-south-1.amazoncognito.com/**", (r) => r.fulfill({ status: 200, body: "cognito" }));
    await page.goto("/reports");
    const [req] = await Promise.all([
      page.waitForRequest(/amazoncognito\.com\/oauth2\/authorize/),
      page.getByRole("button", { name: /Continue with Google/ }).first().click(),
    ]);
    const u = new URL(req.url());
    expect(u.searchParams.get("redirect_uri")).toBe("http://localhost:4173/");
    expect(u.searchParams.get("identity_provider")).toBe("Google");
    expect(u.searchParams.get("code_challenge_method")).toBe("S256");
    expect(u.searchParams.get("scope")).toBe("openid email profile");
  });
});

// KNOWN GAP, recorded as an expected failure: a srcdoc frame inherits the page's CSP, so under
// `script-src 'self'; style-src 'self'` the report page's own inline <style>, style="" and
// <script> (render_html.py writes all three) are blocked. The policy or the way the report is
// framed must change before the CSP ships (see web/README.md). When fixed, this test passes
// and Playwright reports it, so the marker is removed.
test.fail("KNOWN GAP: the report page keeps its inline style and script under the site CSP", async ({ page }) => {
  await installMocks(page, {
    signedIn: { approver: true },
    reportHtml:
      '<!doctype html><html lang="en"><head><title>r</title><style>h1{color:rgb(255, 0, 0)}</style></head><body><h1 id="h">Report</h1><script>document.getElementById("h").textContent="script ran"</script></body></html>',
  });
  await page.goto("/reports/rep-1");
  const f = page.frameLocator("iframe[title='Report page']");
  await expect(f.locator("#h")).toHaveText("script ran", { timeout: 2000 });
  expect(await f.locator("#h").evaluate((e) => getComputedStyle(e).color)).toBe("rgb(255, 0, 0)");
});
