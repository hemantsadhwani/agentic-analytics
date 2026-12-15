import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthContext, type Auth } from "@/auth/AuthProvider";
import { byCategory, eventsFor, refusedForecast } from "@/fixtures/answers";
import { json, mockFetch, replay } from "@/agui/mock";
import { resetAguiAvailability } from "@/agui/run";
import { investigationEvents } from "@/fixtures/investigation";
import { Ask, CHIPS, INVESTIGATE, healthLine } from "./Ask";

const auth: Auth = {
  status: "out", env: "dev", google: true, name: "", approver: false, note: "", token: null,
  signIn: vi.fn(), signOut: vi.fn(), setServerName: vi.fn(),
};
const health = { ok: true, enabled: true, today: { calls: 9, call_cap: 300 }, forecast_store: { have_copy: true, checked_seconds_ago: 3 } };

function mount(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AuthContext.Provider value={auth}>
        <MemoryRouter initialEntries={[path]}>
          <Ask />
        </MemoryRouter>
      </AuthContext.Provider>
    </QueryClientProvider>,
  );
}

let f: ReturnType<typeof mockFetch>;
beforeEach(() => {
  resetAguiAvailability();
  f = mockFetch({
    "/api/health": () => json(health),
    "/api/agui": (init) => {
      const q = JSON.parse(String(init?.body)).messages[0].content as string;
      return replay(eventsFor(/forecast/i.test(q) ? refusedForecast : byCategory));
    },
  });
  vi.stubGlobal("fetch", f);
});
afterEach(() => vi.unstubAllGlobals());

describe("Ask", () => {
  it("/?q= fills the box and asks, exactly once", async () => {
    mount("/?q=" + encodeURIComponent("What were internet sales by product category in 2013?"));
    expect(screen.getByLabelText("Your question")).toHaveValue("What were internet sales by product category in 2013?");
    await screen.findByText("Internet sales (USD) by Product Category");
    expect(f.calls.filter((c) => c.url === "/api/agui")).toHaveLength(1);
    expect(screen.getByText("Answered")).toBeInTheDocument();
  });

  it("a ?q= over 300 characters is ignored", async () => {
    mount("/?q=" + "x".repeat(301));
    await waitFor(() => expect(f.calls.some((c) => c.url === "/api/health")).toBe(true));
    expect(f.calls.some((c) => c.url === "/api/agui")).toBe(false);
  });

  it("the health line, as app.js wrote it", async () => {
    mount("/");
    await screen.findByText(/Today: 9 of 300 questions used\./);
    expect(healthLine({ enabled: false, calls: 1, callCap: 2, noForecastStore: false })).toBe("Paused by the owner.");
    expect(healthLine({ enabled: true, calls: 1, callCap: 2, noForecastStore: true })).toMatch(/No forecast store loaded yet\./);
  });

  it("a chip asks at once; a refusal shows its choice, and the choice asks the rephrased question", async () => {
    const user = userEvent.setup();
    mount("/");
    await user.click(screen.getByRole("button", { name: /A forecast that does not exist/ }));
    await screen.findByText("Forecasts are in units sold, not dollars.");
    expect(screen.getByText("Refused", { selector: "span" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "units sold" }));
    await waitFor(() => expect(screen.getByLabelText("Your question")).toHaveValue("What is the forecast for Bikes in Germany next quarter in units sold?"));
    expect(f.calls.filter((c) => c.url === "/api/agui")).toHaveLength(2);
  });

  it("four ontology chips, each with its own question", () => {
    const onto = CHIPS.filter((c) => c.tag === "Ontology");
    expect(onto.map((c) => c.q)).toEqual([
      "What were sales in Canada last month?",
      "What was the margin on Road Bikes in 2013?",
      "Total sales by reseller in 2013",
      "Internet sales in the North region in 2013",
    ]);
    mount("/");
    expect(screen.getByRole("button", { name: /Refuses a join that double-counts/ })).toBeInTheDocument();
  });

  it("an Investigate group with exactly three chips; one click asks with live progress and draws the plan", async () => {
    expect(INVESTIGATE).toEqual([
      "Why did total sales fall in December 2013?",
      "Why did reseller sales jump in Q1 2013?",
      "Why did total units fall in June 2013?",
    ]);
    f = mockFetch({ "/api/health": () => json(health), "/api/agui": () => replay(investigationEvents()) });
    vi.stubGlobal("fetch", f);
    const user = userEvent.setup();
    mount("/");
    const group = screen.getByRole("group", { name: "Investigate" });
    const chips = within(group).getAllByRole("button");
    expect(chips.map((c) => c.textContent)).toEqual(INVESTIGATE);
    await user.click(chips[0]!);
    expect(screen.getByLabelText("Your question")).toHaveValue("Why did total sales fall in December 2013?");
    await screen.findByRole("region", { name: "The plan" });
    await screen.findByText(/^Data gap: December 2013 has no reseller data: reseller data ends on 29 November 2013/);
    const sent = f.calls.find((c) => c.url === "/api/agui")!.body as { forwardedProps: unknown; messages: { content: string }[] };
    expect(sent.forwardedProps).toEqual({ progress: "1" });
    expect(sent.messages[0]!.content).toBe("Why did total sales fall in December 2013?");
  });

  it("typing and Enter asks (keyboard only)", async () => {
    const user = userEvent.setup();
    mount("/");
    await user.click(screen.getByLabelText("Your question"));
    await user.keyboard("What were internet sales by product category in 2013?{Enter}");
    await screen.findByText("Internet sales (USD) by Product Category");
  });

  it("signed out with Google on: both sign-in buttons and the Google caption", () => {
    mount("/");
    expect(screen.getByRole("button", { name: /Continue with Google/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Sign in with a test account/ })).toBeInTheDocument();
    expect(screen.getByText(/We keep your first name, not your e-mail/)).toBeInTheDocument();
  });
});
