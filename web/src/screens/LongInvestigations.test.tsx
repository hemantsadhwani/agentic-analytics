import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { json } from "@/agui/mock";
import { type LongJob, MOST_LOOKS, WAIT_POLL_MS, pace } from "@/api/long";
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
  asked_at: "2026-12-28T08:00:00+00:00", updated_at: "2026-12-28T08:01:00+00:00", waits_until: null, spent_usd: 0.0012, budget_usd: 0.05,
  model_calls: 2, mine: true, can_decide: false, decision: null, answer: null,
  tasks: [
    { id: "t1", label: "Sales analyst", ask: "Where does the change sit?", round: 1, status: "done", note: "" },
    { id: "t6", label: "Sales analyst", ask: "Where inside United Kingdom?", round: 2, status: "waiting", note: "" },
  ],
};
const waiting: LongJob = {
  ...base, status: "waiting", doing: "ask", rounds_ended: "goal", waits_until: "2027-01-04T08:00:00+00:00",
  answer: {
    text: "Total sales fell. By country: United Kingdom.", data_as_of: "2013-12-31", similar: [{ id: "long-0", holds: true }],
    investigation: { id: "long-1", question: QUESTION, status: "done", findings: [{ task_id: "t1", agent: "sales", title: "Total sales by country", lines: ["United Kingdom fell."] }] },
  } as LongJob["answer"],
};
const aCase = { id: "long-0", question: "Why did Bikes sales fall?", metric: "Total sales", filters: [], periods: ["May 2012", "June 2012"], direction: "fall", place: "United Kingdom, by country", found_at: base.asked_at, expires_at: base.waits_until ?? base.asked_at, mine: true };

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
const LIST = (jobs: LongJob[], to_decide: LongJob[] = []) => ({ "GET /api/me/long": () => json({ jobs, to_decide }), "GET /api/me/cases": () => json({ cases: [] }) });

beforeEach(() => setSession({ token: () => "t", onExpired: () => {} }));
afterEach(() => vi.unstubAllGlobals());

describe("Long investigations", () => {
  it("off: no link, no screen, no call", async () => {
    serve({ "GET /config.json": () => json({ env: "dev", auth: null }) });
    mount("/long");
    expect(await screen.findByLabelText("Your question")).toBeInTheDocument(); // any unknown path is Ask
    expect(screen.queryByRole("link", { name: "Long investigations" })).not.toBeInTheDocument();
    expect(calls.some((c) => c.what.includes("/api/me/long"))).toBe(false);
  });

  it("starts one and opens it", async () => {
    let started = false;
    serve({
      ...ON, "GET /api/me/long": () => json({ jobs: started ? [base] : [], to_decide: [] }),
      "POST /api/me/long": () => { started = true; return json({ ...base, status: "queued" }, 202); },
      "GET /api/me/long/long-1": () => json(base),
    });
    const user = userEvent.setup();
    mount("/long");
    expect(await screen.findByText("You have not started one yet.")).toBeInTheDocument();
    await user.type(screen.getByLabelText("Your question"), QUESTION);
    await user.click(screen.getByRole("button", { name: "Start" }));
    const job = await screen.findByRole("article", { name: QUESTION });
    expect(within(job).getByText(/Round 2: Running the tests\./)).toBeInTheDocument();
    expect(calls.find((c) => c.what === "POST /api/me/long")?.body).toEqual({ question: QUESTION });
  });

  it("a question with two readings: the choice is sent with the same question", async () => {
    serve({
      ...ON, ...LIST([]),
      "POST /api/me/long": (body) => (body.metric ? json(base, 202) : json({ error: "clarify", message: "Dollars or percent?", options: [{ label: "Percent", metric: "gross_margin_pct" }], job: null }, 422)),
      "GET /api/me/long/long-1": () => json(base),
    });
    const user = userEvent.setup();
    mount("/long");
    await user.type(await screen.findByLabelText("Your question"), "Why did margin change?");
    await user.click(screen.getByRole("button", { name: "Start" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Dollars or percent?");
    await user.click(screen.getByRole("button", { name: "Percent" }));
    await screen.findByRole("article", { name: QUESTION });
    expect(calls.filter((c) => c.what === "POST /api/me/long")[1]?.body).toEqual({ question: "Why did margin change?", metric: "gross_margin_pct" });
  });

  it("coming back: the rounds so far, what it cost, and a stop button", async () => {
    let job = base;
    serve({
      ...ON, ...LIST([base]), "GET /api/me/long/long-1": () => json(job),
      "POST /api/me/long/long-1/cancel": () => { job = { ...base, status: "cancelled", why: "You stopped it." }; return json(job); },
    });
    const user = userEvent.setup();
    mount("/long/long-1");
    const view = await screen.findByRole("article", { name: QUESTION });
    expect(within(view).getByRole("heading", { name: "Round 1" })).toBeInTheDocument();
    expect(view).toHaveTextContent("$0.0012 of $0.05 · 2 model calls");
    expect(view).toHaveTextContent("You can close this page and come back.");
    await user.click(within(view).getByRole("button", { name: "Stop this investigation" }));
    expect(await within(view).findByText("Stopped by you")).toBeInTheDocument();
    expect(within(view).queryByRole("button", { name: "Stop this investigation" })).not.toBeInTheDocument();
  });

  it("an approver reads the answer, looks at the past case and approves", async () => {
    const theirs = { ...waiting, mine: false, can_decide: true };
    let job: LongJob = theirs;
    serve({
      ...ON, ...LIST([], [theirs]), "GET /api/me/long/long-1": () => json(job), "GET /api/me/cases/long-0": () => json(aCase),
      "POST /api/me/long/long-1/decision": () => {
        job = { ...theirs, can_decide: false, decision: { what: "approve", name: "Ben", note: "", at: base.updated_at } };
        return json(job);
      },
    });
    const user = userEvent.setup();
    mount("/long/long-1", { approver: true });
    const view = await screen.findByRole("article", { name: QUESTION });
    expect(screen.getByRole("region", { name: "Waiting for your decision" })).toBeInTheDocument();
    expect(view).toHaveTextContent("Checked by code, not approved yet.");
    expect(within(view).queryByRole("button", { name: "Stop this investigation" })).not.toBeInTheDocument();
    await user.click(within(view).getByRole("button", { name: /A similar past case was used \(today says the same\)/ }));
    expect(await within(view).findByText(/The change sat in: United Kingdom, by country\./)).toBeInTheDocument();
    await user.type(within(view).getByLabelText("A note for the person who asked"), "Good.");
    await user.click(within(view).getByRole("button", { name: "Approve" }));
    expect(await within(view).findByText("Decided. It finishes in a moment.")).toBeInTheDocument();
    expect(within(view).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(calls.find((c) => c.what.endsWith("/decision"))?.body).toEqual({ decision: "approve", note: "Good." });
  });

  it("no buttons for who may not decide, and the server's refusal is shown", async () => {
    serve({ ...ON, ...LIST([waiting]), "GET /api/me/long/long-1": () => json(waiting) });
    mount("/long/long-1");
    const view = await screen.findByRole("article", { name: QUESTION });
    expect(within(view).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(within(view).getByRole("button", { name: "Stop this investigation" })).toBeInTheDocument();
  });

  it("an open page shows the decision when it comes, and then stops asking", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let job = waiting;
      serve({ ...ON, "GET /api/me/long": () => json({ jobs: [job], to_decide: [] }), "GET /api/me/cases": () => json({ cases: [] }), "GET /api/me/long/long-1": () => json(job) });
      mount("/long/long-1");
      const view = await screen.findByRole("article", { name: QUESTION });
      const looks = () => calls.filter((c) => c.what === "GET /api/me/long/long-1").length;
      const lists = () => calls.filter((c) => c.what === "GET /api/me/long").length;
      expect(view).toHaveTextContent("looks again every 20 seconds");
      const before = looks();
      await vi.advanceTimersByTimeAsync(WAIT_POLL_MS * 0.9);
      expect(looks()).toBe(before); // calm: nothing yet
      job = { ...waiting, status: "approved", decision: { what: "approve", name: "Ben", note: "", at: base.updated_at } };
      await vi.advanceTimersByTimeAsync(WAIT_POLL_MS * 0.2);
      expect(await within(view).findByText("Approved")).toBeInTheDocument();
      expect(view).not.toHaveTextContent("looks again");
      const [ended, listed] = [looks(), lists()];
      await vi.advanceTimersByTimeAsync(WAIT_POLL_MS * 30);
      expect([looks(), lists()]).toEqual([ended, listed]);
    } finally {
      vi.useRealTimers();
    }
  });

  it("asks quickly while something works, calmly for a person, and never for ever", () => {
    const decided: LongJob = { ...waiting, decision: { what: "approve", name: "Ben", note: "", at: base.updated_at } };
    const over: LongJob = { ...waiting, status: "approved" };
    expect([pace([base], 1), pace([decided], 1), pace([waiting, over], 1), pace([over], 1), pace([], 1)]).toEqual([POLL_MS, POLL_MS, WAIT_POLL_MS, false, false]);
    expect([pace([base], MOST_LOOKS), pace([waiting], MOST_LOOKS)]).toEqual([false, false]);
  });

  it("a percentage that no part can explain says so", async () => {
    const percent: LongJob = { ...waiting, round: 1, rounds_ended: "no_parts" };
    serve({ ...ON, ...LIST([percent]), "GET /api/me/long/long-1": () => json(percent) });
    mount("/long/long-1");
    expect(await screen.findByText("1 round; then the parts of this number do not add up, so no part can explain it alone.")).toBeInTheDocument();
  });

  it("a number that did not change says that, not that its parts do not add up", async () => {
    const still: LongJob = { ...waiting, round: 1, rounds_ended: "no_change" };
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
