// Approvals, Agents, Quality, the thumbs and the agent filter: every state in light and in dark, on
// the real build under the strict CSP. Each state passes axe and leaves a picture in
// web/screenshots/tower/ for a person to look at.
import path from "node:path";
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page, type Route } from "@playwright/test";
import { eventsFor } from "../../src/fixtures/answers";
import { opsWithAgents } from "../../src/fixtures/opsAgents";
import { opsBody, sqlTrace } from "../../src/fixtures/trace";
import { sseText } from "../../src/agui/mock";
import { answerFor, cspViolations, installMocks, tower, type MockOptions } from "./mock";
import { pictureFolder } from "./wide_font";

const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];
const QUESTION = "What were internet sales by product category in 2013?";

type State = {
  name: string;
  address: string;
  /** a sentence on the page once the state is reached */
  shows: string | RegExp;
  signedIn?: MockOptions["signedIn"];
  /** answers that differ from the filled ones, by path; "never" keeps the page loading */
  answers?: Record<string, { status?: number; body: unknown } | "never">;
  /** what the person does first */
  act?: (page: Page) => Promise<void>;
};

const APPROVER = { approver: true, name: "Asha" };
const refused = { status: 429, body: { error: "limit", message: "Please wait a minute." } };
const actions = tower("approvals").actions as object[];
const nothingMeasured = { scores: [], feedback: [], notes: [], planted_faults: null, without_planted_fault: [] };
const proofRan = { planted: 20, found: 15, fixed: 9, bad_fixes_let_through: 1, ran_at: "2026-12-30T09:00:00Z" };
const press = (name: string) => async (page: Page) => page.getByRole("button", { name, exact: true }).click();

const STATES: State[] = [
  { name: "approvals-filled", address: "/approvals", signedIn: APPROVER, shows: "Audit trail: every decision" },
  { name: "approvals-reader", address: "/approvals", signedIn: { approver: false }, shows: /^Only an approver can decide/,
    answers: { "/api/tower/approvals": { body: { actions: actions.slice(0, 1).map((one) => ({ ...one, you_may_decide: false })) } } } },
  { name: "approvals-empty", address: "/approvals", signedIn: APPROVER, shows: "Nobody has decided anything yet.",
    answers: { "/api/tower/approvals": { body: { actions: [] } }, "/api/tower/audit": { body: { rows: [] } } } },
  { name: "approvals-error", address: "/approvals", signedIn: APPROVER, shows: "Please wait a minute.",
    answers: { "/api/tower/approvals": refused, "/api/tower/audit": refused } },
  { name: "approvals-loading", address: "/approvals", signedIn: APPROVER, shows: "Loading the decisions…",
    answers: { "/api/tower/approvals": "never", "/api/tower/audit": "never" } },
  { name: "approvals-signed-out", address: "/approvals", shows: /Sign in to see what waits/ },
  { name: "agents-filled", address: "/agents", shows: /97% in release-abc1234/ },
  { name: "agents-one-open", address: "/agents", shows: "71df984613ec", act: async (page) => page.getByText("Models, prompts and skills").first().click() },
  { name: "agents-empty", address: "/agents", shows: "No agent is described yet.", answers: { "/api/agents": { body: { release: "local", agents: [], calls_without_stamp: [] } } } },
  { name: "agents-error", address: "/agents", shows: "Please wait a minute.", answers: { "/api/agents": refused } },
  { name: "agents-loading", address: "/agents", shows: "Loading the agents…", answers: { "/api/agents": "never" } },
  { name: "quality-filled", address: "/quality", shows: "The planted-fault proof has not run yet." },
  { name: "quality-proof-ran", address: "/quality", shows: "Mark missed", answers: { "/api/quality": { body: { ...tower("quality"), planted_faults: proofRan } } } },
  { name: "quality-empty", address: "/quality", shows: "Not run yet: no release has gone through these tests.", answers: { "/api/quality": { body: nothingMeasured } } },
  { name: "quality-error", address: "/quality", shows: "Please wait a minute.", answers: { "/api/quality": refused } },
  { name: "quality-loading", address: "/quality", shows: "Loading the scores…", answers: { "/api/quality": "never" } },
  { name: "ops-all-agents", address: "/ops", shows: "All agents" },
  { name: "ops-one-agent", address: "/ops", shows: "planner", act: async (page) => void (await page.getByLabel("Agent", { exact: true }).selectOption("Investigation")) },
  { name: "ops-agent-without-answers", address: "/ops?agent=report", shows: "Report worked on none of these answers." },
  { name: "ops-no-stamps", address: "/ops", shows: /^No answer below names its agent yet/, answers: { "/api/ops": { body: opsBody } } },
  { name: "thumbs-before", address: `/ask?q=${encodeURIComponent(QUESTION)}`, shows: "Was this answer helpful?" },
  { name: "thumbs-up", address: `/ask?q=${encodeURIComponent(QUESTION)}`, shows: "Thank you. You said: helpful.", act: press("Helpful") },
  { name: "thumbs-down", address: `/ask?q=${encodeURIComponent(QUESTION)}`, shows: "Thank you. You said: not helpful.", act: press("Not helpful") },
  { name: "thumbs-not-kept", address: `/ask?q=${encodeURIComponent(QUESTION)}`, shows: "Please wait a minute.", act: press("Helpful"),
    answers: { "/api/feedback": refused } },
];

const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

async function mockState(page: Page, { signedIn, answers = {} }: State) {
  await installMocks(page, { signedIn });
  await page.route("**/api/ops", (route) => json(route, opsWithAgents));
  await page.route("**/api/feedback", (route) => json(route, tower("feedback"), 201));
  await page.route("**/api/agui", (route) => {
    const answer = answerFor(QUESTION);
    return route.fulfill({ contentType: "text/event-stream", body: sseText(eventsFor({ ...answer, blocks: [...answer.blocks, sqlTrace] })) });
  });
  for (const [address, answer] of Object.entries(answers)) {
    await page.route(`**${address}`, (route) => (answer === "never" ? undefined : json(route, answer.body, answer.status)));
  }
}

async function openState(page: Page, state: State) {
  await mockState(page, state);
  await page.goto(state.address);
  await state.act?.(page);
  await expect(page.getByText(state.shows).first()).toBeAttached();
}

for (const colorScheme of ["light", "dark"] as const) {
  test.describe(`oversight, ${colorScheme}`, () => {
    test.use({ colorScheme, viewport: { width: 1280, height: 900 } });
    for (const state of STATES) {
      test(`${state.name} passes axe`, async ({ page }) => {
        await openState(page, state);
        await expect(page.getByText("Drawing the chart…")).toHaveCount(0);
        if (state.name.startsWith("thumbs")) await page.getByRole("group", { name: "Was this answer helpful?" }).scrollIntoViewIfNeeded();
        await page.screenshot({ path: path.join(pictureFolder("tower"), `${state.name}-${colorScheme}.png`), fullPage: !state.name.startsWith("thumbs") });
        const found = await new AxeBuilder({ page }).withTags(TAGS).analyze();
        expect(found.violations.filter((one) => one.impact === "serious" || one.impact === "critical").map((one) => one.id)).toEqual([]);
        expect(await cspViolations(page)).toEqual([]);
      });
    }
  });
}

test.describe("oversight on a phone", () => {
  test.use({ viewport: { width: 375, height: 800 } });
  for (const name of ["approvals-filled", "agents-filled", "quality-filled", "ops-one-agent", "thumbs-up"]) {
    test(`${name} fits 375 pixels`, async ({ page }) => {
      await openState(page, STATES.find((state) => state.name === name)!);
      await page.screenshot({ path: path.join(pictureFolder("tower"), `${name}-phone.png`), fullPage: true });
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
    });
  }
});

test("the thumbs work with the keyboard alone", async ({ page }) => {
  await openState(page, STATES.find((state) => state.name === "thumbs-before")!);
  const up = page.getByRole("button", { name: "Helpful", exact: true });
  await up.focus();
  await page.keyboard.press("Enter");
  await expect(up).toHaveAttribute("aria-pressed", "true");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Space");
  await expect(page.getByRole("button", { name: "Not helpful" })).toHaveAttribute("aria-pressed", "true");
  await expect(up).toHaveAttribute("aria-pressed", "false");
});
