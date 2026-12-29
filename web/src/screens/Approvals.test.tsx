import { screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Approvals } from "@/api/tower";
import { approvals, audit } from "@/fixtures/tower";
import { openScreen } from "@/test/openScreen";

const open = (waiting: Approvals = approvals) => openScreen("/approvals", { "/api/tower/approvals": waiting, "/api/tower/audit": audit });
afterEach(() => vi.unstubAllGlobals());

describe("Approvals", () => {
  it("shows what waits: the ticket, who gets it, its rules, and the way to the decision", async () => {
    open();
    const waiting = await screen.findByRole("region", { name: "Waiting for a person" });
    const [gap, change] = (await within(waiting).findAllByRole("heading", { level: 3 })).map((title) => title.closest("li")!);
    expect(gap).toHaveTextContent("Missing data · ticket for Data team");
    expect(gap).not.toHaveTextContent("Replay");
    expect(change).toHaveTextContent("Replay");
    expect(change).toHaveTextContent("Sales change · ticket for Sales manager, all regions");
    expect(change).toHaveTextContent("No personal data: passed");
    expect(change).toHaveTextContent("Opened 29 Dec 2026, 09:24 UTC. Closes undecided on 5 Jan 2027.");
    expect(within(change!).getByRole("link", { name: /^Decide on this case\s*: All products/ })).toHaveAttribute("href", "/cases/C-d9fb0fc2d7");
    expect(within(waiting).getByRole("link", { name: "review the reports" })).toHaveAttribute("href", "/reports");
  });

  it("lets somebody who is no approver read, and says who decides", async () => {
    open({ actions: approvals.actions.slice(0, 1).map((one) => ({ ...one, you_may_decide: false })) });
    expect(await screen.findByText(/^Only an approver can decide\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /^Read this case\s*: Reseller/ })).toBeInTheDocument();
    expect(screen.queryByText("Decide on this case")).not.toBeInTheDocument();
  });

  it("lists every decision: when, who, what, about what, and why in plain words", async () => {
    open();
    const table = await screen.findByRole("table", { name: "Audit trail: every decision" });
    const lines = within(table).getAllByRole("row").slice(1);
    expect(lines).toHaveLength(audit.rows.length);
    expect(lines[0]).toHaveTextContent(/29 Dec 2026, 09:00 UTC.*Asha.*Ticket closed.*The cause was confirmed/);
    expect(lines[1]).toHaveTextContent(/Approved.*No reason needed/);
    expect(lines[3]).toHaveTextContent(/Rejected.*The wrong point stood out/);
    expect(within(lines[3]!).getByRole("link")).toHaveAttribute("href", "/cases/C-c863c454a9");
    expect(lines[4]).toHaveTextContent(/Ravi.*Monthly business review \(report\)/);
    expect(within(lines[4]!).getByRole("link")).toHaveAttribute("href", "/reports/rep-1");
  });

  it("tells a visitor what is here and why sign-in is needed, and asks the service for nothing", async () => {
    const calls = openScreen("/approvals", {}, { status: "out", token: null, approver: false });
    expect(await screen.findByText(/Nothing leaves the system without a yes from a named person\. Sign in to see what waits/)).toBeInTheDocument();
    expect(within(screen.getByRole("main")).getByRole("button", { name: "Continue with Google" })).toBeInTheDocument();
    expect(calls.filter((call) => call.url.startsWith("/api/tower"))).toEqual([]);
  });
});
