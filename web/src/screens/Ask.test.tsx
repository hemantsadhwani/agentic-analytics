import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthContext, type Auth } from "@/auth/AuthProvider";
import { byCategory, eventsFor, refusedForecast } from "@/fixtures/answers";
import { json, mockFetch, replay } from "@/agui/mock";
import { resetAguiAvailability } from "@/agui/run";
import { Ask, CHIPS, healthLine } from "./Ask";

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
  it("/ask?q= fills the box and asks, exactly once", async () => {
    mount("/ask?q=" + encodeURIComponent("What were internet sales by product category in 2013?"));
    expect(screen.getByLabelText("Your question")).toHaveValue("What were internet sales by product category in 2013?");
    await screen.findByText("Internet sales (USD) by Product Category");
    expect(f.calls.filter((c) => c.url === "/api/agui")).toHaveLength(1);
    expect(screen.getByText("Answered")).toBeInTheDocument();
  });

  it("a ?q= over 300 characters is ignored", async () => {
    mount("/ask?q=" + "x".repeat(301));
    await waitFor(() => expect(f.calls.some((c) => c.url === "/api/health")).toBe(true));
    expect(f.calls.some((c) => c.url === "/api/agui")).toBe(false);
  });

  it("the health line, as app.js wrote it", async () => {
    mount("/ask");
    await screen.findByText(/Today: 9 of 300 questions used\./);
    expect(healthLine({ enabled: false, calls: 1, callCap: 2, noForecastStore: false, investigate: null, investigateCaps: null })).toBe("Paused by the owner.");
    expect(healthLine({ enabled: true, calls: 1, callCap: 2, noForecastStore: true, investigate: null, investigateCaps: null })).toMatch(/No forecast store loaded yet\./);
  });

  it("a chip asks at once; a refusal shows its choice, and the choice asks the rephrased question", async () => {
    const user = userEvent.setup();
    mount("/ask");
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
    mount("/ask");
    expect(screen.getByRole("button", { name: /Refuses a join that double-counts/ })).toBeInTheDocument();
  });

  it("two chips show the fine-tuned small model, and the page names it", () => {
    const slm = CHIPS.filter((c) => c.tag === "Fine-tuned SLM");
    expect(slm.map((c) => c.q)).toEqual([
      "How much did the online store bring in during 2012?",
      "Top 5 states by online orders in 2012",
    ]);
    mount("/ask");
    expect(screen.getByText("Amazon Nova Micro, fine-tuned")).toBeInTheDocument();
    expect(screen.queryByText(/in Mumbai/)).toBeNull();
  });

  it("no Investigate chip row: one quiet link to the Investigate page", () => {
    mount("/ask");
    expect(screen.queryByRole("group", { name: "Investigate" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Why did/ })).toBeNull();
    const link = screen.getByRole("link", { name: "Why did it change? Multi-agent investigations" });
    expect(link).toHaveAttribute("href", "/investigate");
  });

  it("typing and Enter asks (keyboard only)", async () => {
    const user = userEvent.setup();
    mount("/ask");
    await user.click(screen.getByLabelText("Your question"));
    await user.keyboard("What were internet sales by product category in 2013?{Enter}");
    await screen.findByText("Internet sales (USD) by Product Category");
  });

  it("signed out with Google on: only Google is offered, and the Google caption", () => {
    mount("/ask");
    expect(screen.getByRole("button", { name: /Continue with Google/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Sign in with a test account/ })).not.toBeInTheDocument();
    expect(screen.getByText(/We keep your first name, not your e-mail/)).toBeInTheDocument();
  });

  it("?test-account brings back the test-account sign-in (the four-eyes demo)", () => {
    mount("/?test-account");
    expect(screen.getByRole("button", { name: /Sign in with a test account/ })).toBeInTheDocument();
  });
});
