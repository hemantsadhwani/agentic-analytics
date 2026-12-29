// The six control-tower screens through the app's own routes: the menu, the four states of each screen,
// and where the first screen went.
import { screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { json } from "@/agui/mock";
import { agents, approvals, audit, boardsByStep, cases, casesByStep, quality, summary } from "@/fixtures/tower";
import { VISITOR, visit } from "@/test/app";
import { HEADLINE } from "./ControlRoom";

const waiting = casesByStep.wait_for_person;
const CASE = `/api/tower/cases/${waiting.id}`;
const FILLED: Record<string, unknown> = {
  "/api/tower/summary": summary,
  "/api/tower/cases": cases,
  [CASE]: waiting,
  [`${CASE}/board`]: boardsByStep.wait_for_person,
  "/api/tower/approvals": approvals,
  "/api/tower/audit": audit,
  "/api/agents": agents,
  "/api/quality": quality,
};
const EMPTY: Record<string, unknown> = {
  "/api/tower/cases": { cases: [] },
  "/api/tower/approvals": { actions: [] },
  "/api/tower/audit": { rows: [] },
  "/api/agents": { release: "local", agents: [], calls_without_stamp: [] },
  "/api/quality": { scores: [], feedback: [], notes: [], planted_faults: null, without_planted_fault: [] },
};

function serve(answer: (path: string) => Response | Promise<Response>) {
  vi.stubGlobal("fetch", (async (input: RequestInfo | URL) =>
    answer(new URL(input instanceof Request ? input.url : String(input), "http://localhost").pathname)) as typeof fetch);
}
const from = (bodies: Record<string, unknown>) => (path: string) => (path in bodies ? json(bodies[path]) : json({ error: "not_found" }, 404));

afterEach(() => vi.unstubAllGlobals());

const SCREENS: [path: string, title: string, shown: string | RegExp][] = [
  ["/", "Control room", "Approvals waiting"],
  ["/cases", "Cases", waiting.title],
  [`/cases/${waiting.id}`, waiting.title, "The agents have finished. A person decides what happens next."],
  ["/approvals", "Approvals", waiting.title],
  ["/agents", "Agents", "investigation"],
  ["/quality", "Quality", "The planted-fault proof has not run yet."],
];

describe("the control tower's screens", () => {
  it("has seven menu items in the order of the work", async () => {
    serve(from(FILLED));
    visit("/");
    const menu = screen.getByRole("navigation", { name: "Main" });
    expect(within(menu).getAllByRole("link").map((link) => [link.textContent, link.getAttribute("href")])).toEqual([
      ["Control room", "/"], ["Cases", "/cases"], ["Approvals", "/approvals"], ["Agents", "/agents"],
      ["Operations", "/ops"], ["Quality", "/quality"], ["Ask", "/ask"],
    ]);
    expect(await screen.findByText(HEADLINE)).toBeInTheDocument();
  });

  it.each(SCREENS)("%s shows its title and its data", async (path, title, shown) => {
    serve(from(FILLED));
    visit(path);
    expect(await screen.findByRole("heading", { level: 1, name: title })).toBeInTheDocument();
    expect(await screen.findByText(shown)).toBeInTheDocument();
  });

  it.each(SCREENS)("%s says that it loads", async (path) => {
    serve(() => new Promise<Response>(() => {}));
    visit(path);
    expect((await screen.findAllByText(/^Loading (the|what)/)).length).toBeGreaterThan(0);
  });

  it.each(SCREENS)("%s shows the service's own words when it refuses", async (path) => {
    serve(() => json({ error: "limit", message: "Please wait a minute." }, 429));
    visit(path);
    expect((await screen.findAllByText("Please wait a minute.")).length).toBeGreaterThan(0);
  });

  it.each([
    ["/cases", "There is no case yet."],
    ["/approvals", "Nothing waits for a person."],
    ["/agents", "No agent is described yet."],
    ["/quality", "Not run yet: no release has gone through these tests."],
  ])("%s says when there is nothing", async (path, words) => {
    serve(from(EMPTY));
    visit(path);
    expect(await screen.findByText(words)).toBeInTheDocument();
  });

  it("asks a visitor to sign in before it shows approvals", async () => {
    serve(from(FILLED));
    visit("/approvals", VISITOR);
    expect(await screen.findByRole("heading", { name: "Approvals" })).toBeInTheDocument();
    expect(screen.queryByText(waiting.title)).not.toBeInTheDocument();
  });

  it("sends an old link with a question to Ask", async () => {
    serve(() => new Promise<Response>(() => {}));
    visit("/?q=" + encodeURIComponent("What were sales in 2013?"));
    await waitFor(() => expect(screen.getByLabelText("Your question")).toHaveValue("What were sales in 2013?"));
  });
});
