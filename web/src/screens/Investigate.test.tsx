import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { json, mockFetch, replay } from "@/agui/mock";
import { resetAguiAvailability } from "@/agui/run";
import { readHealth } from "@/api/views";
import { investigationEvents } from "@/fixtures/investigation";
import { ADR_URL, Investigate } from "./Investigate";
import { EXAMPLES, INVESTIGATE } from "./investigate/examples";

const CAPS = { tasks_per_round: 6, rounds: 2, model_calls: 14, usd: 0.02, hard_stop_seconds: 75 };
const healthOn = { ok: true, enabled: true, today: { calls: 9, call_cap: 300 }, investigate: { enabled: true, planner_model: "deepseek.v3.2", caps: CAPS } };

function mount(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Investigate />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

let f: ReturnType<typeof mockFetch>;
const use = (health: unknown) => {
  f = mockFetch({ "/api/health": () => json(health), "/api/agui": () => replay(investigationEvents()) });
  vi.stubGlobal("fetch", f);
};
beforeEach(() => {
  resetAguiAvailability();
  use(healthOn);
});
afterEach(() => vi.unstubAllGlobals());

describe("Investigate", () => {
  it("three example cards, each with its question and what it shows", () => {
    expect(INVESTIGATE).toEqual([
      "Why did total sales fall in December 2013?",
      "Why did reseller sales jump in Q1 2013?",
      "Why did total units fall in June 2013?",
    ]);
    mount("/investigate");
    const cards = within(screen.getByRole("list", { name: "Example questions" })).getAllByRole("button");
    expect(cards.map((c) => c.textContent)).toEqual(EXAMPLES.map((e) => e.q + e.label));
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Why did it change\? ?Several agents investigate at the same time\.$/);
    expect(screen.getByText("Live run · not a recording")).toBeInTheDocument();
    expect(screen.getByLabelText("Your question")).toHaveAttribute("placeholder", "Ask why a number changed between two periods");
    expect(screen.getByLabelText("Your question")).toHaveAttribute("maxLength", "300");
    const adr = screen.getByRole("link", { name: "Design record: ADR-0035" });
    expect(adr).toHaveAttribute("href", ADR_URL);
    expect(adr).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("a card asks with live progress; the board fills, the answer draws findings but not a second plan", async () => {
    const user = userEvent.setup();
    mount("/investigate");
    await user.click(screen.getByRole("button", { name: /^Why did total sales fall in December 2013\?/ }));
    expect(screen.getByLabelText("Your question")).toHaveValue("Why did total sales fall in December 2013?");
    await screen.findByRole("article", { name: "Why did total sales fall in December 2013?" });
    const board = screen.getByRole("region", { name: "The run board" });
    await waitFor(() => expect(board).toHaveAttribute("data-phase", "done"));
    expect(board.querySelectorAll("[data-task-card]")).toHaveLength(5);
    expect(within(board).getByText("4 tasks · planner · 1 follow-up")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "The plan" })).toBeNull(); // the board shows the plan
    expect(screen.getByRole("article", { name: "Total sales by channel" })).toBeInTheDocument();
    expect(within(board).getByText("12 of 14")).toBeInTheDocument();
    const sent = f.calls.find((c) => c.url === "/api/agui")!.body as { forwardedProps: unknown; messages: { content: string }[] };
    expect(sent.forwardedProps).toEqual({ progress: "1" });
    expect(sent.messages[0]!.content).toBe("Why did total sales fall in December 2013?");
  });

  it("/investigate?q= fills the box and asks, exactly once", async () => {
    mount("/investigate?q=" + encodeURIComponent("Why did total units fall in June 2013?"));
    expect(screen.getByLabelText("Your question")).toHaveValue("Why did total units fall in June 2013?");
    // the mocked stream is the December run whatever is asked: wait for its end
    await waitFor(() => expect(screen.getByRole("region", { name: "The run board" })).toHaveAttribute("data-phase", "done"));
    expect(f.calls.filter((c) => c.url === "/api/agui")).toHaveLength(1);
  });

  it("switched off: one plain line, the cards and the box disabled", async () => {
    use({ ...healthOn, investigate: { enabled: false, planner_model: "x", caps: CAPS } });
    mount("/investigate");
    await screen.findByText("Investigations are switched off right now.");
    for (const b of within(screen.getByRole("list", { name: "Example questions" })).getAllByRole("button")) expect(b).toBeDisabled();
    expect(screen.getByLabelText("Your question")).toBeDisabled();
    expect(screen.getByRole("button", { name: "Ask" })).toBeDisabled();
  });

  it("health: a missing investigate field is unknown, not off; caps are read only when complete", () => {
    expect(readHealth({ ok: true }).investigate).toBeNull();
    expect(readHealth({ investigate: false }).investigate).toBe(false);
    expect(readHealth({ investigate: { error: "KeyError" } }).investigate).toBeNull();
    expect(readHealth(healthOn).investigateCaps).toEqual({ tasksPerRound: 6, rounds: 2, modelCalls: 14, usd: 0.02, hardStopSeconds: 75 });
    expect(readHealth({ investigate: { enabled: true, caps: null } }).investigateCaps).toBeNull();
    expect(readHealth({ investigate: { enabled: true, caps: { model_calls: 14 } } }).investigateCaps).toBeNull();
  });
});
