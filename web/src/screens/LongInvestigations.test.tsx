import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { json } from "@/agui/mock";
import { type LongJob, MOST_LOOKS, pace } from "@/api/long";
import { POLL_MS } from "@/api/queries";
import { setSession } from "@/api/client";
import { AppRoutes } from "@/App";
import { AuthContext, type Auth } from "@/auth/AuthProvider";

const auth: Auth = {
  status: "in", env: "dev", google: true, name: "Asha", approver: false, note: "", token: "t",
  signIn: vi.fn(), signOut: vi.fn(), setServerName: vi.fn(),
};
const QUESTION = "Why did Bikes sales in Europe fall in June 2012?";
const base: LongJob = {
  id: "long-1", question: QUESTION, understood: [], status: "running", doing: "test", round: 2, rounds_ended: "", why: "",
  asked_at: "2026-12-28T08:00:00+00:00", updated_at: "2026-12-28T08:01:00+00:00", spent_usd: 0.0012, budget_usd: 0.05,
  model_calls: 2, stopping: false, answer: null,
  tasks: [
    { id: "t1", label: "Sales analyst", ask: "Where does the change sit?", round: 1, status: "done", note: "" },
    { id: "t6", label: "Sales analyst", ask: "Where inside United Kingdom?", round: 2, status: "waiting", note: "" },
  ],
};
const done: LongJob = {
  ...base, status: "done", doing: "write", rounds_ended: "goal",
  answer: {
    text: "Total sales fell. By country: United Kingdom.", data_as_of: "2013-12-31", similar: [{ id: "long-0", holds: true }],
    investigation: { id: "long-1", question: QUESTION, status: "done", findings: [{ task_id: "t1", agent: "sales", title: "Total sales by country", lines: ["United Kingdom fell."] }] },
  } as LongJob["answer"],
};
const aCase = { id: "long-0", question: "Why did Bikes sales fall?", metric: "Total sales", filters: [], periods: ["May 2012", "June 2012"], direction: "fall", place: "United Kingdom, by country", found_at: base.asked_at, expires_at: "2027-06-26T08:00:00+00:00", mine: true };

type Route = (body: Record<string, unknown>) => Response;
let calls: { what: string; body: Record<string, unknown> }[] = [];

function serve(routes: Record<string, Route>) {
  calls = [];
  vi.stubGlobal("fetch", (async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = input instanceof Request ? input : new Request(new URL(String(input), "http://localhost"), init);
    const what = `${request.method} ${new URL(request.url).pathname}`;
    const text = request.method === "GET" ? "" : await request.text();
    const body = text ? (JSON.parse(text) as Record<string, unknown>) : {};
    calls.push({ what, body });
    return routes[what]?.(body) ?? json({ error: "not_found", message: "No such thing here." }, 404);
  }) as typeof fetch);
}

function mount(path: string, who: Partial<Auth> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AuthContext.Provider value={{ ...auth, ...who }}>
        <MemoryRouter initialEntries={[path]}>
          <AppRoutes />
        </MemoryRouter>
      </AuthContext.Provider>
    </QueryClientProvider>,
  );
}

const ON = { "GET /config.json": () => json({ env: "dev", auth: null, long_investigations: true }) };
const LIST = (jobs: LongJob[]) => ({ "GET /api/me/long": () => json({ jobs }), "GET /api/me/cases": () => json({ cases: [] }) });

beforeEach(() => setSession({ token: () => "t", expired: () => false, onExpired: () => {} }));
afterEach(() => vi.unstubAllGlobals());

describe("Long investigations", () => {
  it("off: no link, no screen, no call", async () => {
    serve({ "GET /config.json": () => json({ env: "dev", auth: null }) });
    mount("/long");
    expect(await screen.findByLabelText("Your question")).toBeInTheDocument(); // any unknown path is Ask
    expect(screen.queryByRole("link", { name: "Long investigations" })).not.toBeInTheDocument();
    expect(calls.some((c) => c.what.includes("/api/me/long"))).toBe(false);
  });

  it("none yet: it leads to the place where every investigation starts", async () => {
    serve({ ...ON, ...LIST([]) });
    mount("/long");
    expect(await screen.findByText(/You have none yet\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Ask why a number changed" })).toHaveAttribute("href", "/investigate");
    expect(screen.queryByLabelText("Your question")).not.toBeInTheDocument();
  });

  it("the answer is there as soon as it is done, and nobody is asked to approve it", async () => {
    serve({ ...ON, ...LIST([done]), "GET /api/me/long/long-1": () => json(done), "GET /api/me/cases/long-0": () => json(aCase) });
    const user = userEvent.setup();
    mount("/long/long-1", { approver: true });
    const view = await screen.findByRole("article", { name: QUESTION });
    expect(view).toHaveTextContent("Total sales fell. By country: United Kingdom.");
    expect(view).not.toHaveTextContent(/approv/i);
    expect(within(view).queryByRole("button", { name: "Stop this investigation" })).not.toBeInTheDocument();
    await user.click(within(view).getByRole("button", { name: /A similar past case was used \(today says the same\)/ }));
    expect(await within(view).findByText(/The change sat in: United Kingdom, by country\./)).toBeInTheDocument();
  });

  it("an open page shows the answer when it comes, and then stops asking", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let job = base;
      serve({ ...ON, "GET /api/me/long": () => json({ jobs: [job] }), "GET /api/me/cases": () => json({ cases: [] }), "GET /api/me/long/long-1": () => json(job) });
      mount("/long/long-1");
      const view = await screen.findByRole("article", { name: QUESTION });
      expect(view).toHaveTextContent("Round 2: Looking up possible causes.");
      job = done;
      await vi.advanceTimersByTimeAsync(POLL_MS * 1.2);
      expect(await within(view).findByText("Done")).toBeInTheDocument();
      expect(view).not.toHaveTextContent("looks again");
      const looks = calls.length;
      await vi.advanceTimersByTimeAsync(POLL_MS * 30);
      expect(calls.length).toBe(looks);
    } finally {
      vi.useRealTimers();
    }
  });

  it("asks while something works, and never for ever", () => {
    expect([pace([base], 1), pace([done], 1), pace([done, base], 1), pace([], 1), pace([base], MOST_LOOKS)]).toEqual([POLL_MS, false, POLL_MS, false, false]);
  });

  it("coming back: the rounds so far, what it cost, and a stop button", async () => {
    let job = base;
    serve({
      ...ON, ...LIST([base]), "GET /api/me/long/long-1": () => json(job),
      "POST /api/me/long/long-1/cancel": () => { job = { ...base, stopping: true }; return json(job); },
    });
    const user = userEvent.setup();
    mount("/long/long-1");
    const view = await screen.findByRole("article", { name: QUESTION });
    expect(within(view).getByRole("heading", { name: "Round 1" })).toBeInTheDocument();
    expect(view).toHaveTextContent("$0.0012 of $0.05 · 2 model calls");
    expect(view).toHaveTextContent("You can close this page and come back.");
    await user.click(within(view).getByRole("button", { name: "Stop this investigation" }));
    expect(await within(view).findByText("It stops in a moment.")).toBeInTheDocument();
    expect(within(view).queryByRole("button", { name: "Stop this investigation" })).not.toBeInTheDocument();
  });

  it("a percentage that no part can explain says so", async () => {
    const percent: LongJob = { ...done, round: 1, rounds_ended: "no_parts" };
    serve({ ...ON, ...LIST([percent]), "GET /api/me/long/long-1": () => json(percent) });
    mount("/long/long-1");
    expect(await screen.findByText("1 round; then the parts of this number do not add up, so no part can explain it alone.")).toBeInTheDocument();
  });

  it("a number that did not change says that, not that its parts do not add up", async () => {
    const still: LongJob = { ...done, round: 1, rounds_ended: "no_change" };
    serve({ ...ON, ...LIST([still]), "GET /api/me/long/long-1": () => json(still) });
    mount("/long/long-1");
    expect(await screen.findByText("1 round; then the number did not change between the two periods.")).toBeInTheDocument();
  });

  it("an id that is not yours says so in the server's words", async () => {
    serve({ ...ON, ...LIST([]) });
    mount("/long/somebody-elses");
    expect(await screen.findByText("No such thing here.")).toBeInTheDocument();
  });

  it("your past cases can be deleted", async () => {
    let cases = [aCase];
    serve({
      ...ON, ...LIST([]), "GET /api/me/cases": () => json({ cases }),
      "DELETE /api/me/cases/long-0": () => { cases = []; return json({ cases }); },
    });
    const user = userEvent.setup();
    mount("/long");
    await user.click(await screen.findByRole("button", { name: "Delete the past case: Why did Bikes sales fall?" }));
    await vi.waitFor(() => expect(screen.queryByText("Past cases from you")).not.toBeInTheDocument());
    expect(calls.some((c) => c.what === "DELETE /api/me/cases/long-0")).toBe(true);
  });
});
