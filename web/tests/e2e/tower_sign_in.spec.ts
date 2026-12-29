// A page that is loaded while somebody is signed in: a reload, a second tab, a ticket's link. The service
// answers a visitor and a person differently here, and a visitor's answer comes late, as over a real network.
import { expect, test, type Page, type Request } from "@playwright/test";
import type { CaseSummary } from "../../src/api/tower";
import { installMocks, tower } from "./mock";
import { TowerCase, whole } from "./tower_case";

const json = (body: unknown, status = 200) => ({ status, contentType: "application/json", body: JSON.stringify(body) });
const isVisitor = (request: Request) => !request.headers()["authorization"];
const NOTHING_HERE = "No such thing here.";

/** A signed-in approver with `one` prepared case. What a visitor would get is empty. Returns the calls that
 *  went out as a visitor's. */
async function prepared(page: Page, one: TowerCase): Promise<string[]> {
  const asVisitor: string[] = [];
  await installMocks(page, { signedIn: { approver: true, name: "asha" } });
  await one.install(page);
  await page.route("**/api/tower/**", async (route) => {
    if (!isVisitor(route.request())) return route.fallback();
    const { pathname } = new URL(route.request().url());
    asVisitor.push(pathname);
    await new Promise((later) => setTimeout(later, 400));
    if (pathname.endsWith("/summary")) return route.fulfill(json({ open_cases: 0, approvals_waiting: 0, agents_at_work: 0, cost_today_usd: 0 }));
    if (pathname.endsWith("/cases")) return route.fulfill(json({ cases: [] }));
    return route.fulfill(json({ error: "not_found", message: NOTHING_HERE }, 404));
  });
  return asVisitor;
}

function waitingCase(): TowerCase {
  const one = new TowerCase();
  one.appeared = 1;
  one.at("wait_for_person");
  return one;
}
const card = (page: Page, title: string) => page.getByRole("list", { name: "Cases" }).getByRole("button", { name: title });

test("after a reload the control room shows the person's own waiting case and numbers", async ({ page }) => {
  const asVisitor = await prepared(page, waitingCase());
  await page.goto("/");
  await expect(card(page, whole.title)).toBeVisible();
  await page.reload();
  await expect(page.getByText("Approver", { exact: true })).toBeVisible();
  await expect(card(page, whole.title)).toBeVisible();
  await expect(page.getByRole("region", { name: "Today" })).toContainText("1Approvals waiting");
  await expect(page.getByText(/^There is no open case/)).toHaveCount(0);
  expect(asVisitor).toEqual([]);
});

test("a case opened by its address is there, and is never said to be missing", async ({ page }) => {
  const asVisitor = await prepared(page, waitingCase());
  await page.addInitScript((words) => {
    const seen = window as unknown as { __missing: boolean };
    seen.__missing = false;
    new MutationObserver(() => (seen.__missing ||= document.body?.textContent?.includes(words) ?? false)).observe(document, { childList: true, subtree: true, characterData: true });
  }, NOTHING_HERE);
  await page.goto(`/cases/${whole.id}`);
  await expect(page.getByRole("heading", { level: 1, name: whole.title })).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve" })).toBeEnabled();
  expect(await page.evaluate(() => (window as unknown as { __missing: boolean }).__missing)).toBe(false);
  expect(asVisitor).toEqual([]);
});

test("a second tab leads to the prepared cases without pressing the replay button", async ({ page }) => {
  const one = waitingCase();
  await prepared(page, one);
  const second: CaseSummary = { ...(tower("cases").cases as CaseSummary[]).find((each) => each.id === whole.id)!, id: "C-0000000002", title: "Bikes sold 12% under forecast in June 2013" };
  const pressed: string[] = [];
  page.on("request", (request) => request.method() === "POST" && pressed.push(new URL(request.url()).pathname));
  await page.route("**/api/tower/cases", (route) => {
    if (isVisitor(route.request())) return route.fallback();
    const first = { ...second, id: whole.id, title: whole.title, status: one.one.status, closed_as: one.one.closed_as ?? null };
    return route.fulfill(json({ cases: [first, second] }));
  });
  await page.goto("/");
  await expect(card(page, second.title)).toBeVisible();
  await card(page, whole.title).click();
  await expect(page.getByRole("button", { name: "Approve" })).toBeEnabled();

  await page.route(/\/api\/tower\/cases\/[^/]+\/decision$/, (route) => {
    one.at("close", { closed_as: "rejected", decision: { decision: "reject", reason: null, edited_title: null, edited_body: null, by: "u:asha", at: new Date().toISOString() } });
    return route.fulfill(json(one.one));
  });
  await page.getByRole("button", { name: "Reject", exact: true }).click();
  await page.getByRole("button", { name: "Reject this ticket" }).click();
  await expect(page.getByText("Another case needs a person:")).toBeVisible();
  await page.getByRole("button", { name: "Open this case" }).click();
  await expect(page).toHaveURL(new RegExp(`case=${second.id}`));
  expect(pressed.filter((path) => path.endsWith("/replay") || path.endsWith("/warmup"))).toEqual([]);
});

for (const [address, shown] of [["/cases", whole.title], ["/approvals", "Waiting for a person"], ["/quality", "Feedback by week"], ["/agents", "Four ways to talk"]] as const) {
  test(`${address} asks as the person from the first request on`, async ({ page }) => {
    const asVisitor = await prepared(page, waitingCase());
    await page.goto(address);
    await expect(page.getByText(shown).first()).toBeVisible();
    await expect(page.getByText(/^Loading/)).toHaveCount(0);
    expect(asVisitor).toEqual([]);
  });
}
