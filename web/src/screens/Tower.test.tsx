// The six control-tower screens through the app's own routes: the menu, the four states of each screen,
// and where the first screen went.
import { render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { json } from "@/agui/mock";
import { AppRoutes } from "@/App";
import { AuthContext, type Auth } from "@/auth/AuthProvider";
import { agents, approvals, audit, boardsByStep, cases, casesByStep, quality, summary } from "@/fixtures/tower";
import { HEADLINE } from "./ControlRoom";

const auth: Auth = {
  status: "in", env: "dev", google: true, name: "Asha", approver: true, note: "", token: "t",
  signIn: vi.fn(), signOut: vi.fn(), setServerName: vi.fn(),
};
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
  "/api/agents": { release: "local", agents: [] },
  "/api/quality": { scores: [], feedback: [], notes: [], planted_faults: null },
};

function serve(answer: (path: string) => Response | Promise<Response>) {
  vi.stubGlobal("fetch", (async (input: RequestInfo | URL) =>
    answer(new URL(input instanceof Request ? input.url : String(input), "http://localhost").pathname)) as typeof fetch);
}
const from = (bodies: Record<string, unknown>) => (path: string) => (path in bodies ? json(bodies[path]) : json({ error: "not_found" }, 404));

function mount(path: string, who: Partial<Auth> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <AuthContext.Provider value={{ ...auth, ...who }}>
        <MemoryRouter initialEntries={[path]}>
          <AppRoutes />
        </MemoryRouter>
      </AuthContext.Provider>
    </QueryClientProvider>,
  );
}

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
    mount("/");
    const menu = screen.getByRole("navigation", { name: "Main" });
    expect(within(menu).getAllByRole("link").map((link) => [link.textContent, link.getAttribute("href")])).toEqual([
      ["Control room", "/"], ["Cases", "/cases"], ["Approvals", "/approvals"], ["Agents", "/agents"],
      ["Operations", "/ops"], ["Quality", "/quality"], ["Ask", "/ask"],
    ]);
    expect(await screen.findByText(HEADLINE)).toBeInTheDocument();
  });

  it.each(SCREENS)("%s shows its title and its data", async (path, title, shown) => {
    serve(from(FILLED));
    mount(path);
    expect(await screen.findByRole("heading", { level: 1, name: title })).toBeInTheDocument();
    expect(await screen.findByText(shown)).toBeInTheDocument();
  });

  it.each(SCREENS)("%s says that it loads", async (path) => {
    serve(() => new Promise<Response>(() => {}));
    mount(path);
    expect((await screen.findAllByText(/^Loading (the|what)/)).length).toBeGreaterThan(0);
  });

  it.each(SCREENS)("%s shows the service's own words when it refuses", async (path) => {
    serve(() => json({ error: "limit", message: "Please wait a minute." }, 429));
    mount(path);
    expect((await screen.findAllByText("Please wait a minute.")).length).toBeGreaterThan(0);
  });

  it.each([
    ["/cases", "There is no case yet."],
    ["/approvals", "Nothing waits for a person."],
    ["/agents", "No agent is described yet."],
    ["/quality", "Not run yet: no release has gone through these tests."],
  ])("%s says when there is nothing", async (path, words) => {
    serve(from(EMPTY));
    mount(path);
    expect(await screen.findByText(words)).toBeInTheDocument();
  });

  it("asks a visitor to sign in before it shows approvals", async () => {
    serve(from(FILLED));
    mount("/approvals", { status: "out", token: null, approver: false });
    expect(await screen.findByRole("heading", { name: "Approvals" })).toBeInTheDocument();
    expect(screen.queryByText(waiting.title)).not.toBeInTheDocument();
  });

  it("sends an old link with a question to Ask", async () => {
    serve(() => new Promise<Response>(() => {}));
    mount("/?q=" + encodeURIComponent("What were sales in 2013?"));
    await waitFor(() => expect(screen.getByLabelText("Your question")).toHaveValue("What were sales in 2013?"));
  });
});
