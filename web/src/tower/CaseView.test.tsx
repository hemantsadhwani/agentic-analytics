// The case as a viewer sees it, at its own address: who works, what crosses to the other team, how it ends.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Case } from "@/api/tower";
import { boardsByStep, casesByStep, otherCases } from "@/fixtures/tower";
import { boardAt, caseAt } from "@/fixtures/towerPath";
import { serve, visit } from "./testkit";

afterEach(() => vi.unstubAllGlobals());

const whole = casesByStep.wait_for_person;
const board = boardsByStep.wait_for_person;
const address = `/cases/${whole.id}`;
const step = (name: string | RegExp) => screen.findByRole("region", { name });

describe("the live board", () => {
  it("shows four agents, those at work and those that have reported", async () => {
    serve(caseAt(whole, "investigate"), boardAt(board, "investigate", ["sales", "documents"]));
    visit(address);
    const lanes = within(await screen.findByRole("list", { name: "The specialist agents" })).getAllByRole("listitem");
    expect(lanes.map((lane) => [lane.dataset.specialist, lane.dataset.state])).toEqual([
      ["sales", "active"], ["forecast", "done"], ["documents", "active"], ["relationships", "done"],
    ]);
    expect(lanes[1]).toHaveTextContent("Sales were below the forecast range.");
    expect(lanes[1]).toHaveTextContent("3.1 s");
    expect(lanes[0]).toHaveTextContent("Working");
  });

  it.each([
    ["open", "Code opened this case. The agents start next."],
    ["review", "The forecast team's agent is checking its forecast."],
    ["propose", "The action agent is writing the ticket."],
    ["rules", "Code is checking the ticket against the rules."],
    ["act", "The person said yes. The ticket tool is opening the ticket."],
  ] as const)("at %s it says who is at work", async (status, sentence) => {
    serve(caseAt(whole, status), boardAt(board, status));
    visit(address);
    expect(await screen.findByText(sentence)).toBeInTheDocument();
  });

  it("reads a running case again until it waits for a person", async () => {
    const service = serve(caseAt(whole, "rules"), boardAt(board, "rules"));
    visit(address);
    await screen.findByText("Code is checking the ticket against the rules.");
    service.answers[`GET /api/tower/cases/${whole.id}`] = whole;
    service.answers[`GET /api/tower/cases/${whole.id}/board`] = board;
    expect(await screen.findByRole("button", { name: "Approve" }, { timeout: 3000 })).toBeEnabled();
    const looks = service.sent.length;
    await new Promise((later) => setTimeout(later, 1300));
    expect(service.sent).toHaveLength(looks);
  });

  it("keeps the last state on screen when the connection drops", async () => {
    const service = serve(caseAt(whole, "review"), boardAt(board, "review"));
    visit(address);
    await screen.findByText("The forecast team's agent is checking its forecast.");
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("offline")));
    expect(await screen.findByText(/^The connection dropped/, {}, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.getByText("The forecast team's agent is checking its forecast.")).toBeInTheDocument();
    expect(service.sent.length).toBeGreaterThan(0);
  });
});

describe("folding", () => {
  it("keeps only the step at work open, and a finished one opens again when asked", async () => {
    serve(whole, board);
    visit(address);
    await step("Propose one ticket");
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();
    const investigation = await step("Agents investigate");
    expect(investigation).toHaveTextContent("The Reseller channel fell by 5,937 units, more than the whole change.");
    expect(screen.queryByRole("list", { name: "The specialist agents" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Show: Agents investigate" }));
    expect(screen.getByRole("list", { name: "The specialist agents" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Hide: Agents investigate" }));
    expect(screen.queryByRole("list", { name: "The specialist agents" })).not.toBeInTheDocument();
  });

  it("shows the whole finding while the forecast team's agent works", async () => {
    serve(caseAt(whole, "review"), boardAt(board, "review"));
    visit(address);
    expect(await step("Agents investigate")).toHaveTextContent(/Units sold fell from 14,973.*The Reseller channel fell/);
  });
});

describe("the hand-off", () => {
  it("shows both teams, and the verdict in plain words when it is back", async () => {
    serve(whole, board);
    visit(address);
    const folded = await step("Forecast team's agent");
    expect(folded).toHaveTextContent("Watch this series");
    await userEvent.click(screen.getByRole("button", { name: "Show: Forecast team's agent" }));
    const handOff = within(folded);
    expect(handOff.getByText("another team's agent (A2A)")).toBeInTheDocument();
    expect(handOff.getByRole("group", { name: "This team" })).toBeInTheDocument();
    expect(handOff.getByRole("group", { name: "The forecast team" })).toHaveTextContent("Watch this series");
  });

  it("is not there for missing data", async () => {
    const gap = otherCases.live_data_gap;
    serve(gap, { ...board, case_id: gap.id, rows: board.rows.filter((row) => row.step !== "review") });
    visit(`/cases/${gap.id}`);
    expect(await step("Propose one ticket")).toHaveTextContent("Data team");
    expect(screen.queryByRole("heading", { name: "Forecast team's agent" })).not.toBeInTheDocument();
  });
});

describe("the endings", () => {
  const refused: Case = {
    ...caseAt(whole, "close"),
    closed_as: "refused_by_rules",
    rules: whole.rules?.map((rule) => (rule.rule === "daily_cap" ? { ...rule, passed: false, reason: "20 tickets were opened today, and 20 is the limit." } : rule)),
  };
  const closed = (more: Partial<Case>): Case => ({ ...caseAt(whole, "close"), ...more });

  it("a refused ticket names the rule and asks nobody", async () => {
    serve(refused, boardAt(board, "rules"));
    visit(address);
    const rules = within(await screen.findByRole("list", { name: "The rules" }));
    expect(rules.getByText("Not passed:").closest("li")).toHaveTextContent("Under today's ticket limit20 tickets were opened today");
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it.each([
    [{ closed_as: "no_action", action: null, rules: [] }, /Nothing stood out for a team to act on/],
    [{ closed_as: "failed", finding: null, review: null, action: null, rules: [] }, /A step failed/],
    [{ closed_as: "dismissed" }, /it is no real change/],
    [{ closed_as: "not_decided" }, /Silence is never a yes/],
  ] as const)("%o says why no ticket was opened", async (more, words) => {
    serve(closed(more as Partial<Case>), boardAt(board, "propose"));
    visit(address);
    expect((await screen.findAllByText(words)).length).toBeGreaterThan(0);
    expect(screen.queryByRole("heading", { name: "Open the ticket" })).not.toBeInTheDocument();
  });

  it("a rejected ticket shows the person's reason", async () => {
    const one = otherCases.rejected;
    serve(one, { ...boardAt(board, "close"), case_id: one.id });
    visit(`/cases/${one.id}`);
    expect(await screen.findByText(/Reason: wrong emphasis/)).toBeInTheDocument();
  });
});

describe("how the case ran", () => {
  it("names each agent's prompt with its hash, the release and the cost", async () => {
    serve(whole, board);
    visit(address);
    const facts = await step("How this case ran");
    await waitFor(() => expect(facts).toHaveTextContent("Prompt of the investigation agentwriter @ 9f2c41d07a3b"));
    expect(facts).toHaveTextContent("release-abc1234");
    expect(facts).toHaveTextContent("$0.0062");
  });

  it("shows no hash of another release", async () => {
    serve({ ...whole, release: "release-older99" }, board);
    visit(address);
    const facts = await step("How this case ran");
    await waitFor(() => expect(facts).toHaveTextContent("prompt version not shown"));
    expect(facts).not.toHaveTextContent("9f2c41d07a3b");
  });
});
