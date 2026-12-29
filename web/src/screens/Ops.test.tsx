import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { json, mockFetch } from "@/agui/mock";
import { opsBody, opsTraces } from "@/fixtures/trace";
import { utcTime } from "@/components/time";
import { Ops } from "./Ops";
import { readOps, readOpsTrace } from "./ops/types";

function mount() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/ops"]}>
        <Ops />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const traceRoutes = Object.fromEntries(Object.entries(opsTraces).map(([k, v]) => [`/api/ops/trace/${encodeURIComponent(k)}`, () => json(v)]));

function use(routes: Parameters<typeof mockFetch>[0]) {
  const f = mockFetch(routes);
  vi.stubGlobal("fetch", f);
  return f;
}
afterEach(() => vi.unstubAllGlobals());

describe("Operations page", () => {
  it("names the steps of a case in plain words", async () => {
    const routes = ["case_investigate", "case_review", "case_propose"].map((route) => ({ ...opsBody.by_route[0]!, route }));
    use({ "/api/ops": () => json({ ...opsBody, by_route: routes }) });
    mount();
    const table = within(await screen.findByRole("table", { name: "By route" }));
    for (const name of ["Case investigation", "Case forecast review", "Case ticket draft"]) expect(table.getByText(name)).toBeInTheDocument();
  });

  it("the header, the tiles, the route table and the two lists from /api/ops", async () => {
    use({ "/api/ops": () => json(opsBody) });
    mount();
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Operations · live from this deployment");
    expect(screen.getByText(/^Every question leaves a trace, and so does each step of a case.*These are the last 24 hours/)).toBeInTheDocument();
    const tiles = await screen.findByRole("region", { name: "Totals" });
    for (const [label, value] of [["Answers", "42"], ["Errors", "1"], ["Median time (p50)", "2.6 s"], ["Slow answers (p95)", "11.2 s"], ["Model cost", "$0.0391"], ["Model calls", "97"]] as const) {
      expect(within(tiles).getByText(label).previousElementSibling).toHaveTextContent(value);
    }
    const routes = screen.getByRole("table", { name: "By route" });
    expect(within(routes).getByRole("row", { name: /Investigation 4 10.9 s \$0.0301/ })).toBeInTheDocument();
    expect(within(routes).getByRole("row", { name: /Documents 8 – \$0.0012/ })).toBeInTheDocument();

    const slowest = screen.getByRole("table", { name: "Slowest answers" });
    const rows = within(slowest).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(3);
    expect(rows[0]).toHaveTextContent("17 Dec, 09:15 UTCInvestigationanswered11.35$0.0075817");
    expect(rows[1]).toHaveAttribute("data-error", "true");
    expect(within(rows[1]!).getByText("error")).toHaveClass("text-bad");
    expect(within(screen.getByRole("table", { name: "Recent answers" })).getAllByRole("row")).toHaveLength(4);
    expect(screen.getByText("Updated 17 Dec, 10:00 UTC · refreshes every 30 seconds")).toBeInTheDocument();
    expect(screen.getByText("Alerts and the full operator dashboard live in Amazon CloudWatch.")).toBeInTheDocument();
  });

  it("clicking a row fetches its trace and shows the waterfall, open", async () => {
    const f = use({ "/api/ops": () => json(opsBody), ...traceRoutes });
    const user = userEvent.setup();
    mount();
    const slowest = await screen.findByRole("table", { name: "Slowest answers" });
    await user.click(within(slowest).getByRole("button", { name: "Show the trace of the Investigation answer at 17 Dec, 09:15 UTC" }));
    const panel = await screen.findByTestId("ops-trace");
    expect(within(panel).getByRole("heading")).toHaveTextContent("Trace of the Investigation answer at 17 Dec, 09:15 UTC");
    const table = await within(panel).findByRole("table", { name: "Trace waterfall" });
    expect(within(table).getAllByRole("row")).toHaveLength(18);
    expect(within(panel).getByRole("button", { name: "Trace · 17 spans · 4 model calls · 11.4 s · $0.00758" })).toHaveAttribute("aria-expanded", "true");
    expect(f.calls.map((c) => c.url)).toContain("/api/ops/trace/inv-20261217T091502Z-a1");
    expect(within(slowest).getByRole("button", { name: /Investigation answer/ })).toHaveAttribute("aria-pressed", "true");

    // a whole row is clickable too; a trace the service no longer keeps says so
    await user.click(within(slowest).getAllByRole("row")[2]!);
    expect(await within(screen.getByTestId("ops-trace")).findByText("That trace is no longer kept.")).toBeInTheDocument();
  });

  it("available: false shows the reason calmly, no tiles", async () => {
    use({ "/api/ops": () => json({ available: false, reason: "Tracing is off on this deployment.", window_hours: 24, updated_at: "", totals: {}, by_route: [], slowest: [], recent: [] }) });
    mount();
    expect(await screen.findByText("Tracing is off on this deployment.")).toBeInTheDocument();
    expect(screen.getByText("Not available")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Totals" })).not.toBeInTheDocument();
  });

  it("a failed fetch is a quiet message, never a crash", async () => {
    use({ "/api/ops": () => json({ error: "internal" }, 500) });
    mount();
    expect(await screen.findByText(/Could not reach the operations numbers just now/)).toBeInTheDocument();
    expect(screen.getByText("Alerts and the full operator dashboard live in Amazon CloudWatch.")).toBeInTheDocument();
  });

  it("a network error or a body of the wrong shape is the same quiet message", async () => {
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")));
    const { unmount } = mount();
    expect(await screen.findByText(/Could not reach the operations numbers just now/)).toBeInTheDocument();
    unmount();
    use({ "/api/ops": () => json({ hello: 1 }) });
    mount();
    expect(await screen.findByText(/Could not reach the operations numbers just now/)).toBeInTheDocument();
  });

  it("readers: a trace with a malformed span is refused; times read in UTC", () => {
    expect(readOps({ available: true })?.slowest).toEqual([]);
    expect(readOps("nope")).toBeNull();
    const good = opsTraces["inv-20261217T091502Z-a1"]!;
    expect(readOpsTrace(good)?.trace.spans).toHaveLength(17);
    expect(readOpsTrace({ ...good, trace: { ...good.trace, spans: [{ name: "x", kind: "weird", depth: 0, start_ms: 0, ms: 1 }] } })).toBeNull();
    expect(utcTime("2026-12-17T09:05:00Z")).toBe("17 Dec, 09:05 UTC");
    expect(utcTime("not a time")).toBe("not a time");
  });
});
