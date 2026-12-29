import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { json } from "@/agui/mock";
import { IDLE, type RunSnapshot } from "@/agui/run";
import { setSession } from "@/api/client";
import { AuthContext, type Auth } from "@/auth/AuthProvider";
import { ContinueLong } from "./ContinueLong";

const auth: Auth = {
  status: "in", env: "dev", google: true, name: "Asha", approver: false, note: "", token: "t",
  signIn: vi.fn(), signOut: vi.fn(), setServerName: vi.fn(),
};
const QUESTION = "Why did total units of Components grow in January 2013?";
const ended = (status: string): RunSnapshot =>
  ({ ...IDLE, status: "done", state: { question: QUESTION, status: "answered", blocks: [{ type: "plan", status, tasks: [] }] } }) as unknown as RunSnapshot;
const NAME = "Continue as a long investigation";

let sent: unknown[] = [];
function mount(run: RunSnapshot, { on = true, who = {}, reply = () => json({ id: "long-7" }, 202) }: { on?: boolean; who?: Partial<Auth>; reply?: () => Response } = {}) {
  sent = [];
  vi.stubGlobal("fetch", (async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = input instanceof Request ? input : new Request(new URL(String(input), "http://localhost"), init);
    if (request.method === "GET") return json({ env: "dev", auth: null, long_investigations: on });
    sent.push(await request.json());
    return reply();
  }) as typeof fetch);
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <AuthContext.Provider value={{ ...auth, ...who }}>
        <MemoryRouter>
          <Routes>
            <Route path="/" element={<><p>page</p><ContinueLong run={run} /></>} />
            <Route path="/long/:id" element={<p>the long one</p>} />
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>
    </QueryClientProvider>,
  );
}

beforeEach(() => setSession({ token: () => "t", expired: () => false, onExpired: () => {} }));
afterEach(() => vi.unstubAllGlobals());

describe("Continue as a long investigation", () => {
  it("one click asks the same question again as a long one, and opens it", async () => {
    mount(ended("partial"));
    await userEvent.setup().click(await screen.findByRole("button", { name: NAME }));
    expect(await screen.findByText("the long one")).toBeInTheDocument();
    expect(sent).toEqual([{ question: QUESTION }]);
  });

  it.each([
    ["it finished", ended("done"), {}],
    ["it still runs", { ...ended("partial"), status: "running" } as RunSnapshot, {}],
    ["nobody is signed in", ended("partial"), { who: { status: "out" } as Partial<Auth> }],
    ["long investigations are off", ended("partial"), { on: false }],
    ["it was no investigation", IDLE, {}],
  ])("nothing is offered when %s", async (_why, run, options) => {
    mount(run, options);
    await new Promise((r) => setTimeout(r, 30)); // the site's settings have arrived
    expect(screen.queryByRole("button", { name: NAME })).not.toBeInTheDocument();
  });

  it("a refusal is shown in the server's words, with a link to the job that runs", async () => {
    mount(ended("partial"), { reply: () => json({ error: "one_at_a_time", message: "One of yours is still running.", options: [], job: "long-3" }, 409) });
    await userEvent.setup().click(await screen.findByRole("button", { name: NAME }));
    expect(await screen.findByRole("alert")).toHaveTextContent("One of yours is still running.");
    expect(screen.getByRole("link", { name: "Open it" })).toHaveAttribute("href", "/long/long-3");
  });
});
