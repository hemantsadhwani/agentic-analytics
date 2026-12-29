import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { json, replay } from "@/agui/mock";
import { resetAguiAvailability } from "@/agui/run";
import { setSession } from "@/api/client";
import type { ReviewView } from "@/api/reviews";
import { AuthContext, type Auth } from "@/auth/AuthProvider";
import { FindingBlock } from "@/blocks/components/FindingBlock";
import { findings } from "@/fixtures/investigation";
import {
  AGAIN_TASK_ID,
  AGENT_DONE_TEXT,
  AGENT_WAITS_TEXT,
  CARD_URL,
  NOTE,
  Q_JUNE,
  REPLACED_TEXT,
  agentCompletedReview,
  againReview,
  envelope,
  juneEvents,
  juneForecast,
  refusedReview,
  replacedReview,
  review,
  signedReview,
  submittedReview,
  verdict,
  waitingReview,
  workingReview,
} from "@/fixtures/demandReview";
import { Investigate } from "../Investigate";
import { DemandReview, DemandReviews, dayLabel, monthLabel } from "./DemandReview";
import { POLL_BUSY_MS, POLL_FOR_MS, POLL_WAITING_MS, nextDelay } from "./useDemandReview";

type Call = { method: string; path: string; query: Record<string, string>; body: unknown; auth: string | null };
type Handler = (c: Call) => Response | Promise<Response>;

/** A fetch that records method, path, query, body and the Authorization header. */
function server(routes: Record<string, Handler>) {
  const calls: Call[] = [];
  const fn = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = input instanceof Request ? input : new Request(new URL(String(input), "http://localhost"), init);
    const u = new URL(req.url);
    const text = req.method === "GET" ? "" : await req.clone().text();
    const c: Call = { method: req.method, path: u.pathname, query: Object.fromEntries(u.searchParams), body: text ? JSON.parse(text) : undefined, auth: req.headers.get("authorization") };
    calls.push(c);
    const h = routes[`${c.method} ${c.path}`];
    return h ? h(c) : new Response(JSON.stringify({ error: "not_found" }), { status: 404 });
  }) as typeof fetch;
  return Object.assign(fn, { calls });
}

function auth(over: Partial<Auth> = {}): Auth {
  return { status: "out", env: "dev", google: true, name: "", approver: false, note: "", token: null, signIn: vi.fn(), signOut: vi.fn(), setServerName: vi.fn(), ...over };
}
const SIGNED_IN = () => auth({ status: "in", token: "tok-asha", name: "asha" });

function mount(a: Auth | null, period = "2013-06") {
  setSession({ token: () => a?.token ?? null, expired: () => false, onExpired: () => {} });
  return render(
    <AuthContext.Provider value={a}>
      <DemandReview seriesId="total" period={period} />
    </AuthContext.Provider>,
  );
}

const panel = () => screen.getByRole("region", { name: "Demand-planning agent" });
const step = (name: string) => document.querySelector<HTMLElement>(`[data-step="${name}"]`)!;
/** The strip's steps as [name, state] pairs, in order. */
const strip = () =>
  [...screen.getByTestId("review-strip").querySelectorAll<HTMLElement>("[data-step]")].map((li) => [li.dataset.step, li.dataset.state]);

let f: ReturnType<typeof server>;
const serve = (routes: Record<string, Handler>) => {
  f = server(routes);
  vi.stubGlobal("fetch", f);
};
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("labels", () => {
  it("month, day, and the polling rule per state", () => {
    expect(monthLabel("2013-06")).toBe("June 2013");
    expect(monthLabel("13")).toBe("13");
    expect(dayLabel("2026-12-17T10:02:00Z")).toBe("17 Dec 2026");
    expect([nextDelay("submitted"), nextDelay("working"), nextDelay("input_required")]).toEqual([2000, 2000, 10_000]);
    for (const s of ["completed", "rejected", "failed", "canceled", "unknown", undefined] as const) expect(nextDelay(s)).toBeNull();
  });
});

describe("the demand review panel", () => {
  it("not available: draws nothing (the lookup is the only call)", async () => {
    serve({ "GET /api/reviews": () => json(envelope(null, false)) });
    const { container } = mount(null);
    await waitFor(() => expect(f.calls).toHaveLength(1));
    expect(f.calls[0]).toMatchObject({ method: "GET", path: "/api/reviews", query: { series_id: "total", period: "2013-06" }, auth: null });
    expect(container).toBeEmptyDOMElement();
  });

  it("no review yet, signed out: the offer and the page's sign-in action", async () => {
    serve({ "GET /api/reviews": () => json(envelope(null)) });
    const a = auth();
    mount(a);
    const p = await screen.findByRole("region", { name: "Demand-planning agent" });
    expect(within(p).getByText("A2A")).toBeInTheDocument();
    expect(within(p).getByText("Another team's agent, deployed separately. The sales assistant asks; this agent decides.")).toBeInTheDocument();
    expect(within(p).getByText("June 2013 was outside the forecast band. This agent can re-test its models for this series.")).toBeInTheDocument();
    expect(within(p).queryByRole("button", { name: "Ask for a review" })).toBeNull();
    await userEvent.click(within(p).getByRole("button", { name: "Sign in to ask for a review" }));
    expect(a.signIn).toHaveBeenCalledWith("Google");
  });

  it("signed in: the /api/me/ lookup, Ask posts the series and month, the strip starts at Submitted", async () => {
    serve({
      "GET /api/me/reviews": () => json(envelope(null)),
      "POST /api/me/reviews": () => json(envelope(submittedReview), 202),
    });
    mount(SIGNED_IN());
    const p = await screen.findByRole("region", { name: "Demand-planning agent" });
    expect(f.calls[0]).toMatchObject({ method: "GET", path: "/api/me/reviews", auth: "Bearer tok-asha" });
    await userEvent.click(within(p).getByRole("button", { name: "Ask for a review" }));
    await screen.findByTestId("review-strip");
    const post = f.calls.find((c) => c.method === "POST")!;
    expect(post).toMatchObject({ path: "/api/me/reviews", auth: "Bearer tok-asha" });
    expect(post.body).toEqual({ series_id: "total", period: "2013-06" }); // a first ask sends no `again`
    expect(strip()).toEqual([["Submitted", "now"], ["Working", "next"], ["Verdict", "next"]]);
    expect(within(step("Working")).getByText("Not yet")).toBeInTheDocument();
    expect(screen.queryByTestId("review-again")).toBeNull(); // nothing to run again while it runs
    expect(within(p).getByRole("link", { name: /agent card/ })).toHaveAttribute("href", CARD_URL);
    expect(within(p).getByRole("link", { name: /agent card/ })).toHaveAttribute("target", "_blank");
    expect(within(p).getByRole("link", { name: /agent card/ })).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getByTestId("review-footer")).toHaveTextContent(
      "Reached over A2A 1.0 (HTTP+JSON), OAuth2 client credentials · task 6da3054e · trace 799e8a93",
    );
  });

  it("working: the agent's status line under Working, labelled as the agent's words; changes are announced", async () => {
    serve({ "GET /api/reviews": () => json(envelope(workingReview)) });
    mount(null);
    await screen.findByTestId("review-strip");
    expect(strip()).toEqual([["Submitted", "done"], ["Working", "now"], ["Verdict", "next"]]);
    expect(within(step("Working")).getByText("Re-testing model 3 of 8: auto_ets")).toBeInTheDocument();
    expect(within(step("Working")).getByText("The agent says:")).toHaveClass("sr-only");
    expect(panel().querySelector("[aria-live='polite']")).not.toBeNull();
    expect(screen.queryByTestId("review-verdict")).toBeNull();
  });

  it("waiting, the viewer may sign: the verdict, the agent's sentence, the comment box, Approve posts the decision", async () => {
    const done = review({ ...signedReview, sign_off: { ...signedReview.sign_off!, by_you: true } });
    serve({
      "GET /api/me/reviews": () => json(envelope(waitingReview)),
      "POST /api/me/reviews/6da3054e-bb0b-44b0-9998-217d124b604d/decision": () => json(envelope(done)),
    });
    mount(SIGNED_IN());
    await screen.findByTestId("review-verdict");
    expect(screen.getByText("Raise at the next model review")).toBeInTheDocument();
    expect(strip()).toEqual([["Submitted", "done"], ["Working", "done"], ["Waiting for a demand planner", "now"]]);
    expect(within(step("Waiting for a demand planner")).getByText("Waiting")).toBeInTheDocument();
    const says = screen.getByTestId("review-agent-says");
    expect(says).toHaveTextContent(AGENT_WAITS_TEXT);
    expect(within(says).getByText("The agent says:")).toHaveClass("sr-only");
    expect(screen.getByText(/Review of June 2013: waiting for a demand planner\./)).toHaveClass("sr-only");
    expect(screen.queryByTestId("review-closing")).toBeNull();
    const box = screen.getByLabelText("Your comment (optional)");
    expect(box).toHaveAttribute("maxLength", "300");
    await userEvent.type(box, "Agreed: watch July.");
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    await screen.findByText(/Approved by a demand planner on 17 Dec 2026/);
    expect(screen.getByText(/Approved by a demand planner on 17 Dec 2026/)).toHaveTextContent("(you)");
    expect(f.calls.at(-1)).toMatchObject({ method: "POST", body: { decision: "approve", comment: "Agreed: watch July." } });
    expect(strip()).toEqual([["Submitted", "done"], ["Working", "done"], ["Signed off", "done"]]);
  });

  it("Decline sends decline; the agent's 403 is one calm line", async () => {
    serve({
      "GET /api/me/reviews": () => json(envelope(waitingReview)),
      "POST /api/me/reviews/6da3054e-bb0b-44b0-9998-217d124b604d/decision": () =>
        json({ error: "four_eyes", message: "You asked for this review, so another person must sign it." }, 403),
    });
    mount(SIGNED_IN());
    await userEvent.click(await screen.findByRole("button", { name: "Decline" }));
    expect(await screen.findByTestId("review-error")).toHaveTextContent("You asked for this review, so another person must sign it.");
    expect(f.calls.at(-1)).toMatchObject({ body: { decision: "decline", comment: "" } });
    expect(screen.getByTestId("review-verdict")).toBeInTheDocument(); // the review stays on screen
  });

  it.each([
    ["sign_in", "Sign in as a demand planner to sign this review."],
    ["not_a_planner", "Only a demand planner can sign this review."],
    ["four_eyes", "You asked for this review. Another person must sign it."],
  ] as const)("waiting, cannot sign (%s): one line, no buttons", async (block, line) => {
    serve({ "GET /api/reviews": () => json(envelope(review({ ...waitingReview, can_sign: false, sign_block: block }))) });
    mount(null);
    expect(await screen.findByTestId("review-signoff")).toHaveTextContent(line);
    expect(screen.getByTestId("review-agent-says")).toHaveTextContent(AGENT_WAITS_TEXT);
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    expect(screen.queryByLabelText("Your comment (optional)")).toBeNull();
  });

  it("completed by the agent: badge, code-written reasons, the models with the champion first, the note labelled, the closing line", async () => {
    serve({ "GET /api/reviews": () => json(envelope(agentCompletedReview)) });
    mount(null);
    const v = await screen.findByTestId("review-verdict");
    expect(within(v).getByText("Watch this series")).toBeInTheDocument();
    expect(within(v).getByRole("list", { name: "Why, written by the agent's code" }).querySelectorAll("li")).toHaveLength(3);
    const rows = within(v).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(8);
    expect(rows[0]).toHaveAttribute("data-model", "auto_arima");
    expect(within(rows[0]!).getByText("Champion")).toBeInTheDocument();
    expect(rows[0]).toHaveTextContent("auto_arima" + "Champion" + "9.8" + "1.2" + "11,505" + "19.1");
    expect(within(v).getByRole("columnheader", { name: "Forecast for June 2013" })).toBeInTheDocument();
    expect(within(v).getByText(/actual 9,662/)).toBeInTheDocument();
    const note = screen.getByTestId("review-note");
    expect(within(note).getByText("The agent's note")).toBeInTheDocument();
    expect(within(note).getByText(NOTE)).toBeInTheDocument();
    expect(within(note).getByText("Written by the agent's model; its numbers are checked by the agent's code.")).toBeInTheDocument();
    const closing = screen.getByTestId("review-closing");
    expect(within(closing).getByText("Completed by the agent. No sign-off was asked for.")).toBeInTheDocument();
    expect(within(closing).getByTestId("review-agent-says")).toHaveTextContent(AGENT_DONE_TEXT);
    expect(within(closing).getByText("The agent says:")).toHaveClass("sr-only");
    expect(screen.queryByTestId("review-signoff")).toBeNull();
    expect(strip()).toEqual([["Submitted", "done"], ["Working", "done"], ["Completed by the agent", "done"]]);
    expect(screen.getByText(/Review of June 2013: completed by the agent\./)).toHaveClass("sr-only");
  });

  it("completed by the agent with no sentence: the closing line alone", async () => {
    serve({ "GET /api/reviews": () => json(envelope(review({ ...agentCompletedReview, status_text: "" }))) });
    mount(null);
    expect(await screen.findByTestId("review-closing")).toHaveTextContent("Completed by the agent. No sign-off was asked for.");
    expect(screen.queryByTestId("review-agent-says")).toBeNull();
  });

  it("signed off: the planner's decision, unchanged", async () => {
    serve({ "GET /api/reviews": () => json(envelope(signedReview)) });
    mount(null);
    const v = await screen.findByTestId("review-verdict");
    expect(within(v).getByText("Raise at the next model review")).toBeInTheDocument();
    const so = screen.getByTestId("review-signoff");
    expect(so).toHaveTextContent("Approved by a demand planner on 17 Dec 2026");
    expect(so).not.toHaveTextContent("(you)");
    expect(so).toHaveTextContent("Agreed: raise it at the January review.");
    expect(screen.queryByTestId("review-closing")).toBeNull();
    expect(strip()).toEqual([["Submitted", "done"], ["Working", "done"], ["Signed off", "done"]]);
    expect(screen.getByText(/Review of June 2013: signed off\./)).toHaveClass("sr-only");
  });

  it("a code-written note and a decline say so", async () => {
    const declined = review({
      ...signedReview,
      verdict: { ...verdict, verdict: "re_evaluate", note_source: "code" },
      sign_off: { decision: "decline", comment: "", at: "2026-12-18T08:00:00Z", by_you: false },
    });
    serve({ "GET /api/reviews": () => json(envelope(declined)) });
    mount(null);
    expect(await screen.findByText("Raise at the next model review")).toBeInTheDocument();
    expect(screen.getByText("Written by the agent's code.")).toBeInTheDocument();
    expect(screen.getByTestId("review-signoff")).toHaveTextContent("Declined by a demand planner on 18 Dec 2026");
  });

  it.each([
    ["rejected", refusedReview, "The agent's own record says June 2013 fell inside the band."],
    ["failed", review({ state: "failed" }), "The agent could not finish this review."],
    ["canceled", review({ state: "canceled" }), "The agent could not finish this review."],
  ] as const)("%s: one clear line replaces the strip", async (_s, r, line) => {
    serve({ "GET /api/reviews": () => json(envelope(r)) });
    mount(null);
    expect(await screen.findByTestId("review-ended")).toHaveTextContent(line);
    expect(screen.queryByTestId("review-strip")).toBeNull();
  });

  it("canceled because a newer run replaced it: the agent's sentence, labelled as its words", async () => {
    serve({ "GET /api/reviews": () => json(envelope(replacedReview)) });
    mount(null);
    const ended = await screen.findByTestId("review-ended");
    expect(ended).toHaveTextContent(REPLACED_TEXT);
    expect(ended).not.toHaveTextContent("The agent could not finish this review.");
    expect(within(ended).getByText("The agent says:")).toHaveClass("sr-only");
  });

  it("a part the agent sent that failed its contract is said, not shown", async () => {
    serve({ "GET /api/reviews": () => json(envelope(review({ state: "input_required", not_understood: true }))) });
    mount(null);
    expect(await screen.findByTestId("review-not-understood")).toHaveTextContent("does not understand");
    expect(screen.queryByTestId("review-verdict")).toBeNull();
  });

  it("the agent's words are text, never markup", async () => {
    const evil = '<img src=x onerror="alert(1)"><b>bold</b>';
    serve({ "GET /api/reviews": () => json(envelope(review({ ...agentCompletedReview, status_text: evil, verdict: { ...verdict, note: evil } }))) });
    mount(null);
    const note = await screen.findByTestId("review-note");
    expect(within(note).getByText(evil)).toBeInTheDocument();
    expect(note.querySelector("img")).toBeNull();
    expect(note.querySelector("b")).toBeNull();
    const closing = screen.getByTestId("review-closing");
    expect(within(closing).getByTestId("review-agent-says")).toHaveTextContent(evil);
    expect(closing.querySelector("img")).toBeNull();
    expect(closing.querySelector("b")).toBeNull();
  });

  it.each([
    ["completed by the agent", agentCompletedReview, "The agent re-tests its models again; the earlier review stays in its records."],
    ["signed off", signedReview, "The agent re-tests its models again; the earlier review stays in its records."],
    ["waiting", waitingReview, "A new run replaces this waiting review."],
    ["failed", review({ state: "failed" }), "The agent re-tests its models again; the earlier review stays in its records."],
    ["canceled", replacedReview, "The agent re-tests its models again; the earlier review stays in its records."],
  ] as const)("Run again is offered when signed in: %s", async (_s, r, line) => {
    serve({ "GET /api/me/reviews": () => json(envelope(r)) });
    mount(SIGNED_IN());
    const again = await screen.findByTestId("review-again");
    expect(again).toHaveAccessibleName("Run again");
    expect(again).toBeEnabled();
    expect(again.parentElement).toHaveTextContent(line);
  });

  it.each([
    ["rejected", refusedReview],
    ["submitted", submittedReview],
    ["working", workingReview],
    ["unknown", review({ state: "unknown" })],
  ] as const)("Run again is not offered for a %s review", async (_s, r) => {
    serve({ "GET /api/me/reviews": () => json(envelope(r)) });
    mount(SIGNED_IN());
    await screen.findByRole("region", { name: "Demand-planning agent" });
    expect(screen.queryByTestId("review-again")).toBeNull();
  });

  it("Run again is not offered when signed out", async () => {
    serve({ "GET /api/reviews": () => json(envelope(agentCompletedReview)) });
    mount(auth());
    await screen.findByTestId("review-closing");
    expect(screen.queryByTestId("review-again")).toBeNull();
  });

  it("Run again is disabled while a call is out", async () => {
    let release: (r: Response) => void = () => {};
    serve({
      "GET /api/me/reviews": () => json(envelope(agentCompletedReview)),
      "POST /api/me/reviews": () => new Promise<Response>((ok) => (release = ok)),
    });
    mount(SIGNED_IN());
    await userEvent.click(await screen.findByTestId("review-again"));
    expect(screen.getByTestId("review-again")).toBeDisabled();
    await act(async () => release(json(envelope(againReview), 202)));
    await waitFor(() => expect(step("Submitted")).toHaveAttribute("data-state", "now"));
    expect(screen.queryByTestId("review-again")).toBeNull();
  });

  it("a failed lookup is one calm line", async () => {
    serve({ "GET /api/reviews": () => json({ error: "agent_unavailable", message: "The demand-planning agent did not answer. Try again in a minute." }, 502) });
    const { container } = mount(null);
    await waitFor(() => expect(f.calls).toHaveLength(1));
    expect(container).toBeEmptyDOMElement(); // nothing known yet: nothing drawn, never a broken page
  });

  it("a garbled reply is not drawn", async () => {
    serve({ "GET /api/reviews": () => json({ available: true, review: { id: 5 } }) });
    const { container } = mount(null);
    await waitFor(() => expect(f.calls).toHaveLength(1));
    expect(container).toBeEmptyDOMElement();
  });
});

describe("polling", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  const tick = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
  const reads = () => f.calls.filter((c) => c.method === "GET").length;

  it("every 2 s while it works, every 10 s while it waits, never once finished", async () => {
    const seq: ReviewView[] = [submittedReview, workingReview, workingReview, waitingReview, waitingReview, signedReview];
    let i = 0;
    serve({ "GET /api/reviews": () => json(envelope(seq[Math.min(i++, seq.length - 1)]!)) });
    mount(null);
    await tick(0);
    expect(reads()).toBe(1);
    await tick(POLL_BUSY_MS - 1);
    expect(reads()).toBe(1);
    await tick(1);
    expect(reads()).toBe(2); // working
    await tick(POLL_BUSY_MS);
    expect(reads()).toBe(3); // working
    await tick(POLL_BUSY_MS);
    expect(reads()).toBe(4); // input_required: now every 10 s
    await tick(POLL_BUSY_MS);
    expect(reads()).toBe(4);
    await tick(POLL_WAITING_MS - POLL_BUSY_MS);
    expect(reads()).toBe(5);
    await tick(POLL_WAITING_MS);
    expect(reads()).toBe(6); // completed
    expect(screen.getByTestId("demand-review")).toHaveAttribute("data-state", "completed");
    await tick(60_000);
    expect(reads()).toBe(6);
  });

  it("completed by the agent: never read again; Run again posts again: true, shows the new review and polls it", async () => {
    const seq: ReviewView[] = [againReview, review({ ...againReview, state: "working", status_text: "Re-testing model 1 of 8: auto_arima" })];
    let i = 0;
    serve({
      "GET /api/me/reviews": () => json(envelope(i === 0 ? agentCompletedReview : seq[Math.min(i++, seq.length - 1)]!)),
      "POST /api/me/reviews": () => {
        i = 1;
        return json(envelope(againReview), 202);
      },
    });
    mount(SIGNED_IN());
    await tick(0);
    expect(reads()).toBe(1);
    await tick(60_000);
    expect(reads()).toBe(1); // finished: no polling
    expect(screen.getByTestId("demand-review")).toHaveAttribute("data-state", "completed");
    await act(async () => screen.getByTestId("review-again").click());
    await tick(0);
    const post = f.calls.find((c) => c.method === "POST")!;
    expect(post).toMatchObject({ path: "/api/me/reviews", auth: "Bearer tok-asha" });
    expect(post.body).toEqual({ series_id: "total", period: "2013-06", again: true });
    expect(screen.getByTestId("demand-review")).toHaveAttribute("data-state", "submitted");
    expect(strip()).toEqual([["Submitted", "now"], ["Working", "next"], ["Verdict", "next"]]);
    expect(screen.queryByTestId("review-closing")).toBeNull();
    expect(screen.queryByTestId("review-again")).toBeNull();
    expect(screen.getByTestId("review-footer")).toHaveTextContent(`task ${AGAIN_TASK_ID.slice(0, 8)}`);
    await tick(POLL_BUSY_MS);
    expect(reads()).toBe(2); // the new review is read on the busy rhythm
    expect(screen.getByTestId("demand-review")).toHaveAttribute("data-state", "working");
    await tick(POLL_BUSY_MS);
    expect(reads()).toBe(3);
  });

  it("stops while the tab is hidden and reads at once when it is shown again", async () => {
    serve({ "GET /api/reviews": () => json(envelope(workingReview)) });
    let state: DocumentVisibilityState = "visible";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => state);
    mount(null);
    await tick(0);
    expect(reads()).toBe(1);
    state = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
    await tick(30_000);
    expect(reads()).toBe(1);
    state = "visible";
    document.dispatchEvent(new Event("visibilitychange"));
    await tick(0);
    expect(reads()).toBe(2);
    await tick(POLL_BUSY_MS);
    expect(reads()).toBe(3);
  });

  it("stops after five minutes with a Refresh link that starts again", async () => {
    serve({ "GET /api/reviews": () => json(envelope(waitingReview)) });
    mount(null);
    await tick(0);
    await tick(POLL_FOR_MS);
    const n = reads();
    expect(n).toBe(1 + Math.floor((POLL_FOR_MS - POLL_WAITING_MS) / POLL_WAITING_MS) + 1);
    expect(screen.getByText(/Stopped checking after five minutes\./)).toBeInTheDocument();
    await tick(POLL_FOR_MS);
    expect(reads()).toBe(n);
    await act(async () => screen.getByRole("button", { name: "Refresh" }).click());
    await tick(0);
    expect(reads()).toBe(n + 1);
    expect(screen.queryByText(/Stopped checking/)).toBeNull();
    await tick(POLL_WAITING_MS);
    expect(reads()).toBe(n + 2);
  });

  it("an unmounted panel stops reading", async () => {
    serve({ "GET /api/reviews": () => json(envelope(workingReview)) });
    const { unmount } = mount(null);
    await tick(0);
    unmount();
    await tick(10_000);
    expect(reads()).toBe(1);
  });
});

describe("where the panel appears", () => {
  it("only under a forecast finding that names months, at most three panels", async () => {
    serve({ "GET /api/reviews": () => json(envelope(null)) });
    const { container, rerender } = render(<DemandReviews finding={findings.forecast!} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<DemandReviews finding={{ ...findings.channel!, review_target: { series_id: "total", periods: ["2013-06"] } }} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<DemandReviews finding={{ ...juneForecast, review_target: { series_id: "Bikes", periods: ["2013-04", "2013-05", "2013-06"] } }} />);
    await waitFor(() => expect(screen.getAllByRole("region", { name: "Demand-planning agent" })).toHaveLength(3));
    expect(f.calls.map((c) => c.query.period).sort()).toEqual(["2013-04", "2013-05", "2013-06"]);
  });

  it("a finding on any other page has no slot: no call, nothing drawn", () => {
    serve({});
    render(<FindingBlock block={juneForecast} />);
    expect(screen.getByRole("article", { name: "Forecast against actual (total)" })).toBeInTheDocument();
    expect(f.calls).toHaveLength(0);
  });

  it("the June example on /investigate: the panel sits under the Forecast check's finding", async () => {
    resetAguiAvailability();
    serve({
      "GET /api/health": () => json({ ok: true, enabled: true, today: { calls: 1, call_cap: 300 }, investigate: { enabled: true } }),
      "POST /api/agui": () => replay(juneEvents()),
      "GET /api/reviews": () => json(envelope(agentCompletedReview)),
    });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/investigate?q=" + encodeURIComponent(Q_JUNE)]}>
          <Investigate />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const forecast = await screen.findByRole("article", { name: "Forecast against actual (total)" }, { timeout: 5000 });
    const p = await within(forecast).findByRole("region", { name: "Demand-planning agent" });
    expect(within(p).getByText("Watch this series")).toBeInTheDocument();
    expect(screen.getAllByRole("region", { name: "Demand-planning agent" })).toHaveLength(1);
    expect(f.calls.filter((c) => c.path === "/api/reviews")[0]!.query).toEqual({ series_id: "total", period: "2013-06" });
  });
});
