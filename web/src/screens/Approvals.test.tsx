import { screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Approvals } from "@/api/tower";
import { approvals, audit, casesByStep, otherCases } from "@/fixtures/tower";
import { openScreen } from "@/test/app";

const waitsAs = (id: string) => approvals.actions.find((one) => one.case_id === id)!;
const open = (waiting: Approvals = approvals) => openScreen("/approvals", { "/api/tower/approvals": waiting, "/api/tower/audit": audit });
afterEach(() => vi.unstubAllGlobals());

describe("Approvals", () => {
  it("shows what waits: the ticket, who gets it, its rules, and the way to the decision", async () => {
    open({ actions: [waitsAs(otherCases.live_data_gap.id), waitsAs(casesByStep.wait_for_person.id)] });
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
    open({ actions: [{ ...waitsAs(otherCases.live_data_gap.id), you_may_decide: false }] });
    expect(await screen.findByText(/^Only an approver can decide\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /^Read this case\s*: Reseller/ })).toBeInTheDocument();
    expect(screen.queryByText("Decide on this case")).not.toBeInTheDocument();
  });

  it("shows a yes that opened no ticket as what it is: approved, to be sent again", async () => {
    const kept = waitsAs(otherCases.yes_kept.id);
    open({ actions: [kept] });
    expect(await screen.findByText("Approved, no ticket yet")).toBeInTheDocument();
    expect(screen.getByText(/The ticket system did not answer\. The yes is kept\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /^Send the yes again/ })).toHaveAttribute("href", `/cases/${kept.case_id}`);
  });

  it("lists every decision: when, who, what, about what, and why in plain words", async () => {
    open();
    const table = await screen.findByRole("table", { name: "Audit trail: every decision" });
    const lines = within(table).getAllByRole("row").slice(1);
    expect(lines).toHaveLength(audit.rows.length);
    expect(lines[0]).toHaveTextContent(/29 Dec 2026, 09:00 UTC.*Asha.*Ticket closed.*The cause was confirmed/);
    expect(lines[1]).toHaveTextContent(/Approved.*No reason needed/);
    expect(lines[2]).toHaveTextContent(/Rejected.*Wrong emphasis/);
    expect(within(lines[2]!).getByRole("link")).toHaveAttribute("href", `/cases/${otherCases.rejected.id}`);
    const report = lines[audit.rows.findIndex((row) => row.about === "report")]!;
    expect(report).toHaveTextContent(/Ravi.*Monthly business review \(report\)/);
    expect(within(report).getByRole("link")).toHaveAttribute("href", "/reports/rep-1");
  });

  it("tells a visitor what is here and why sign-in is needed, and asks the service for nothing", async () => {
    const calls = openScreen("/approvals", {}, { status: "out", token: null, approver: false });
    expect(await screen.findByText(/Nothing leaves the system without a yes from a named person\. Sign in to see what waits/)).toBeInTheDocument();
    expect(within(screen.getByRole("main")).getByRole("button", { name: "Continue with Google" })).toBeInTheDocument();
    expect(calls.filter((call) => call.url.startsWith("/api/tower"))).toEqual([]);
  });
});
