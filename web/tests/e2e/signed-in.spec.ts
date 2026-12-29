import { readFileSync } from "node:fs";
import path from "node:path";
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

  test("signed out, /chat asks you to sign in with Google only", async ({ page }) => {
    await installMocks(page);
    await page.goto("/chat");
    await expect(page.getByRole("heading", { name: "Your chat" })).toBeVisible();
    await expect(page.getByRole("button", { name: /Continue with Google/ }).first()).toBeVisible();
    await expect(page.getByRole("button", { name: /test account/i })).toHaveCount(0);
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

// The report frame (ADR-0031): /report-frame.html, framed by URL with sandbox="allow-scripts",
// served with its own CSP; the app page keeps script-src 'self'. The report HTML is a real
// render_html.py page (tests/e2e/fixtures/report.html, made from tests/agents/report/test_render_html.py's state).
const REPORT_HTML = readFileSync(path.resolve(import.meta.dirname, "fixtures/report.html"), "utf-8");

test.describe("the report frame", () => {
  test("a real report page keeps its inline style and script; the app page logs no CSP violation", async ({ page }) => {
    const consoleCsp: string[] = [];
    page.on("console", (m) => {
      if (/Content Security Policy/i.test(m.text())) consoleCsp.push(m.text());
    });
    await installMocks(page, { signedIn: { approver: true }, reportHtml: REPORT_HTML });
    await page.goto("/reports/rep-1");
    const frame = page.locator("iframe[title='Report page']");
    await expect(frame).toHaveAttribute("src", "/report-frame.html");
    await expect(frame).toHaveAttribute("sandbox", "allow-scripts");
    const f = page.frameLocator("iframe[title='Report page']");
    await expect(f.getByRole("heading", { level: 1 })).toHaveText("November 2013");
    // the inline <style> applied: body font from the report's CSS, cards laid out in a grid
    expect(await f.locator(".grid2").evaluate((e) => getComputedStyle(e).display)).toBe("grid");
    // the inline <script> ran: it adds the tooltip element and fills it on hover
    await expect(f.locator(".tip")).toHaveCount(1);
    await f.locator("[data-tip]").first().hover();
    await expect(f.locator(".tip")).toBeVisible();
    expect(await cspViolations(page)).toEqual([]);
    expect(consoleCsp).toEqual([]);
  });

  test("a reload of the frame asks again (ready) and gets the report again", async ({ page }) => {
    await installMocks(page, { signedIn: { approver: true }, reportHtml: REPORT_HTML });
    await page.goto("/reports/rep-1");
    const f = page.frameLocator("iframe[title='Report page']");
    await expect(f.getByRole("heading", { level: 1 })).toHaveText("November 2013");
    await f.locator("body").evaluate(() => window.location.reload());
    await expect(f.getByRole("heading", { level: 1 })).toHaveText("November 2013");
    await expect(f.locator(".tip")).toHaveCount(1);
  });

  test("the viewer ignores a message from anything but its parent, and any other shape", async ({ page }) => {
    // A harness page (no app): the viewer, plus a sibling frame that tries to inject a report.
    await page.route("http://localhost:4173/harness", (r) =>
      r.fulfill({
        contentType: "text/html",
        body: `<!doctype html><html><body>
<iframe id="viewer" src="/report-frame.html" sandbox="allow-scripts"></iframe>
<iframe id="sibling" sandbox="allow-scripts" srcdoc="<script>window.addEventListener('message',function(e){if(e.data==='go'){parent.frames[0].postMessage({type:'aref.report-frame.html',html:'<h1 id=evil>from a sibling</h1>'},'*');parent.postMessage('sent','*')}})</script>"></iframe>
<script>
  window.ready = 0; window.sent = 0;
  window.addEventListener("message", function (e) {
    if (e.data && e.data.type === "aref.report-frame.ready") window.ready++;
    if (e.data === "sent") window.sent++;
  });
</script></body></html>`,
      }),
    );
    await page.goto("http://localhost:4173/harness");
    await expect.poll(() => page.evaluate(() => (window as unknown as { ready: number }).ready)).toBe(1);
    const viewer = page.frameLocator("#viewer");
    // 1) a sibling frame posts a well-formed report: ignored (source is not the parent)
    await page.evaluate(() => (document.getElementById("sibling") as HTMLIFrameElement).contentWindow!.postMessage("go", "*"));
    await expect.poll(() => page.evaluate(() => (window as unknown as { sent: number }).sent)).toBe(1);
    // 2) the parent posts the wrong shapes: ignored
    await page.evaluate(() => {
      const w = (document.getElementById("viewer") as HTMLIFrameElement).contentWindow!;
      w.postMessage("<h1 id=evil>a string</h1>", "*");
      w.postMessage({ type: "something.else", html: "<h1 id=evil>wrong type</h1>" }, "*");
      w.postMessage({ type: "aref.report-frame.html", html: 42 }, "*");
    });
    await page.waitForTimeout(300);
    await expect(viewer.locator("#evil")).toHaveCount(0);
    // 3) the parent posts the expected shape: written
    await page.evaluate(() =>
      (document.getElementById("viewer") as HTMLIFrameElement).contentWindow!.postMessage({ type: "aref.report-frame.html", html: "<h1 id=ok>from the parent</h1>" }, "*"),
    );
    await expect(viewer.locator("#ok")).toHaveText("from the parent");
    await expect(viewer.locator("#evil")).toHaveCount(0);
  });

  test("the viewer path gets the viewer policy, every other path the app policy", async ({ request }) => {
    const viewer = (await request.get("/report-frame.html")).headers()["content-security-policy"];
    const app = (await request.get("/reports/rep-1")).headers()["content-security-policy"];
    expect(viewer).toContain("sandbox allow-scripts");
    expect(viewer).toContain("script-src 'unsafe-inline'");
    expect(app).toContain("script-src 'self'");
    expect(app).not.toContain("unsafe-inline");
  });
});
