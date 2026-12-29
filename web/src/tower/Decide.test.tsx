// The approval: who may press, what is sent, and the ticket that follows.
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { json } from "@/agui/mock";
import type { Case } from "@/api/tower";
import { boardsByStep, casesByStep, otherBoards, otherCases } from "@/fixtures/tower";
import { boardAfterYes, boardAt } from "@/fixtures/towerPath";
import { VISITOR, visit } from "@/test/app";
import { serve } from "./testkit";

afterEach(() => vi.unstubAllGlobals());

const waiting = casesByStep.wait_for_person;
const board = boardsByStep.wait_for_person;
const address = `/cases/${waiting.id}`;
const DECIDE = `POST /api/tower/cases/${waiting.id}/decision`;
const approved: Case = {
  ...waiting, status: "close", closed_as: "ticket_opened",
  decision: { decision: "approve", reason: null, by: "u:asha", at: "2026-12-29T09:30:00Z", edited_title: null, edited_body: null },
  ticket: { id: "SCT-12", backend: "jira", url: "https://example.atlassian.net/browse/SCT-12", status: "open", note: "" },
};
/** What the service answers to a yes: the case still stands at the wait, and the second run starts. */
const decided: Case = { ...waiting, decision: approved.decision };
const press = async (name: string) => userEvent.click(await screen.findByRole("button", { name }));

/** The service with the waiting case, which answers a decision with `after`. */
function deciding(after: Case = approved) {
  const service = serve(waiting, board, { [DECIDE]: after });
  service.answers[`GET /api/tower/cases/${after.id}/board`] = board;
  return service;
}
const sentTo = (service: ReturnType<typeof serve>, call: string) => service.sent.filter((each) => each.call === call).map((each) => each.body);

describe("who may decide", () => {
  it.each([
    ["a visitor", VISITOR, /You started this replay as a visitor/],
    ["a person who is no approver", { approver: false }, /Your account is not an approver/],
  ])("%s sees the three choices, switched off, and why", async (_who, auth, why) => {
    serve(waiting, board);
    visit(address, auth);
    const choices = await screen.findByRole("group", { name: "Your decision" });
    for (const button of within(choices).getAllByRole("button")) expect(button).toBeDisabled();
    expect(within(choices).getAllByRole("button").map((button) => button.textContent?.trim())).toEqual(["Approve", "Edit", "Reject"]);
    expect(choices).toHaveAccessibleDescription(why);
  });

  it("a visitor may sign in for a live case", async () => {
    const live = otherCases.live_data_gap;
    serve(live, otherBoards.live_data_gap);
    visit(`/cases/${live.id}`, VISITOR);
    expect(await screen.findByText(/Sign in at the top of the page/)).toBeInTheDocument();
  });
});

describe("the decision", () => {
  it("approves, and shows the ticket with a link that opens Jira in a new tab", async () => {
    const service = deciding();
    visit(address);
    await screen.findByRole("button", { name: "Approve" });
    service.answers[`GET /api/tower/cases/${waiting.id}`] = approved;
    await press("Approve");
    const link = await screen.findByRole("link", { name: /Open SCT-12 in Jira/ });
    expect(link).toHaveAttribute("href", "https://example.atlassian.net/browse/SCT-12");
    expect(link).toHaveAttribute("target", "_blank");
    expect(sentTo(service, DECIDE)).toEqual([{ decision: "approve" }]);
  });

  it("keeps looking after the yes, through the second run, until the ticket is open", async () => {
    const service = deciding(decided);
    visit(address);
    await screen.findByRole("button", { name: "Approve" });
    const become = (one: Case, shown: typeof board) => {
      service.answers[`GET /api/tower/cases/${waiting.id}`] = one;
      service.answers[`GET /api/tower/cases/${waiting.id}/board`] = shown;
    };
    become(decided, boardAfterYes(board));
    await press("Approve");
    expect(await screen.findByText("The person said yes. The ticket tool is opening the ticket.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    become(approved, boardAt(board, "close"));
    expect(await screen.findByRole("link", { name: /Open SCT-12 in Jira/ }, { timeout: 3000 })).toBeInTheDocument();
  });

  it("stops an edit with more than three sentences before it is sent", async () => {
    const service = deciding();
    visit(address);
    await press("Edit");
    const text = screen.getByRole("textbox", { name: /^Text/ });
    await userEvent.clear(text);
    await userEvent.type(text, "One. Two. Three. Four.");
    await press("Approve with these changes");
    expect(screen.getByRole("alert")).toHaveTextContent("The text has 4 sentences. At most three are allowed.");
    expect(sentTo(service, DECIDE)).toEqual([]);
  });

  it("asks for a change and a reason before it sends an edit, then sends only what changed", async () => {
    const service = deciding();
    visit(address);
    await press("Edit");
    await press("Approve with these changes");
    expect(screen.getByRole("alert")).toHaveTextContent("Change the title or the text first");
    const title = screen.getByRole("textbox", { name: "Title" });
    await userEvent.clear(title);
    await userEvent.type(title, "Reseller sales fell in June 2013");
    expect(screen.getByRole("alert")).toHaveTextContent("Pick the reason for your change.");
    await userEvent.click(screen.getByRole("radio", { name: "Wrong emphasis" }));
    await press("Approve with these changes");
    expect(sentTo(service, DECIDE)).toEqual([
      { decision: "edit", reason: "wrong_emphasis", edited_title: "Reseller sales fell in June 2013", edited_body: null },
    ]);
  });

  it("rejects without a reason", async () => {
    const service = deciding({ ...waiting, status: "close", closed_as: "rejected", decision: { decision: "reject", reason: null, by: "u:asha", at: "2026-12-29T09:30:00Z" } });
    visit(address);
    await press("Reject");
    await press("Reject this ticket");
    expect(sentTo(service, DECIDE)).toEqual([{ decision: "reject", reason: null }]);
  });

  it("keeps the keyboard in place when a form opens and closes", async () => {
    deciding();
    visit(address);
    await press("Reject");
    expect(screen.getByRole("form", { name: "Reject the ticket" })).toHaveFocus();
    await press("Back");
    expect(screen.getByRole("button", { name: "Edit" })).toHaveFocus();
  });

  it("shows the service's words when the case was decided elsewhere", async () => {
    serve(waiting, board, { [DECIDE]: json({ error: "not_now", message: "This case is already decided." }, 409) });
    visit(address);
    await press("Approve");
    expect(await screen.findByText("This case is already decided.")).toBeInTheDocument();
  });

  it("can close a case that is no real change", async () => {
    const service = serve(waiting, board, { [`POST /api/tower/cases/${waiting.id}/dismiss`]: { ...waiting, status: "close", closed_as: "dismissed" } });
    visit(address);
    await press("This is no real change: close the case");
    expect(sentTo(service, `POST /api/tower/cases/${waiting.id}/dismiss`)).toHaveLength(1);
  });
});

describe("a yes whose ticket could not be opened", () => {
  const why = "The ticket could not be opened yet. The yes is kept: send it again in two minutes.";
  const kept = otherCases.yes_kept;
  const broken = otherBoards.yes_kept;
  const edit = { decision: "edit", reason: "wording", edited_title: "Components fell", edited_body: null } as const;
  const stuck = (minutesAgo: number): Case => ({ ...kept, decision: { ...edit, by: "u:asha", at: new Date(Date.now() - minutesAgo * 60_000).toISOString() } });
  const address = `/cases/${kept.id}`;
  const DECIDE = `POST /api/tower/cases/${kept.id}/decision`;

  it("says so, and an approver sends the same yes again after two minutes", async () => {
    const service = serve(stuck(3), broken, { [DECIDE]: stuck(3) });
    visit(address);
    expect(await screen.findByText(why)).toBeInTheDocument();
    await press("Send the yes again");
    expect(sentTo(service, DECIDE)).toEqual([edit]);
    expect(await screen.findByText("Sent again. The ticket tool tries once more.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Send the yes again in \d+ s$/ })).toBeDisabled();
  });

  it("counts down before that", async () => {
    serve(stuck(1), broken);
    visit(address);
    expect(await screen.findByRole("button", { name: /^Send the yes again in (59|60) s$/ })).toBeDisabled();
  });

  it("can also be sent again when the second run never began", async () => {
    serve({ ...stuck(3), status: "wait_for_person" }, boardAfterYes(board));
    visit(address);
    expect(await screen.findByRole("button", { name: "Send the yes again" })).toBeEnabled();
  });

  it("gives nobody else a button", async () => {
    serve(stuck(3), broken);
    visit(address, { approver: false });
    expect(await screen.findByText("An approver can send the yes again.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Send the yes again/ })).not.toBeInTheDocument();
  });
});

describe("a ticket of the built-in list", () => {
  const one: Case = { ...casesByStep.close, outcome: null };

  it("says why it is not in Jira when Jira's daily limit was reached", async () => {
    const noted = otherCases.ticket_note;
    serve(noted, otherBoards.ticket_note);
    visit(`/cases/${noted.id}`);
    expect(await screen.findByText("Jira's limit of 20 tickets a day was reached, so the built-in store was used.")).toBeInTheDocument();
  });

  it("has no link to the page it is on, and an approver says how it ended", async () => {
    const outcome = "POST /api/tower/tickets/T-12/outcome";
    const service = serve(one, boardAt(boardsByStep.close, "close"), { [outcome]: casesByStep.close });
    visit(`/cases/${one.id}`);
    await press("The cause was confirmed");
    expect(sentTo(service, outcome)).toEqual([{ outcome: "cause_confirmed" }]);
    expect(screen.queryByRole("link", { name: /Open the ticket/ })).not.toBeInTheDocument();
  });
});
