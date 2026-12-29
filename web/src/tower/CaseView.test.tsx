// The case as a viewer sees it, at its own address: who works, what crosses to the other team, how it ends.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Case } from "@/api/tower";
import { boardsByStep, casesByStep, otherBoards, otherCases } from "@/fixtures/tower";
import { boardAt, caseAt, withFourAsked } from "@/fixtures/towerPath";
import { visit } from "@/test/app";
import { serve } from "./testkit";

afterEach(() => vi.unstubAllGlobals());

const whole = casesByStep.wait_for_person;
const board = boardsByStep.wait_for_person;
const address = `/cases/${whole.id}`;
const step = (name: string | RegExp) => screen.findByRole("region", { name });

describe("the live board", () => {
  it("shows four agents, those at work and those that have reported", async () => {
    serve(caseAt(whole, "investigate"), boardAt(withFourAsked(board), "investigate", ["sales", "documents"]));
    visit(address);
    const lanes = within(await screen.findByRole("list", { name: "The specialist agents" })).getAllByRole("listitem");
    expect(lanes.map((lane) => [lane.dataset.specialist, lane.dataset.state])).toEqual([
      ["sales", "active"], ["forecast", "done"], ["documents", "active"], ["relationships", "done"],
    ]);
    expect(lanes[1]).toHaveTextContent("Forecast for all products in June 2013: 11,505; actual 9,662: outside the 80% band.");
    expect(lanes[1]).toHaveTextContent("3.1 s");
    expect(lanes[0]).toHaveTextContent("Working");
  });

  it("says of a specialist that was not needed that it was not asked", async () => {
    const one = caseAt(whole, "investigate");
    const service = serve(one, boardAt(board, "investigate", ["sales"]));
    visit(address);
    const lane = async () => within(await screen.findByRole("list", { name: "The specialist agents" })).getAllByRole("listitem")[3];
    expect(await lane()).toHaveTextContent("Not asked yet");
    service.answers[`GET /api/tower/cases/${whole.id}`] = whole;
    service.answers[`GET /api/tower/cases/${whole.id}/board`] = board;
    await userEvent.click(await screen.findByRole("button", { name: "Show: Agents investigate" }, { timeout: 3000 }));
    expect(await lane()).toHaveTextContent("Was not asked this time.");
    expect(await lane()).toHaveTextContent("Not needed");
  });

  it.each([
    ["open", "Code opened this case. The agents start next."],
    ["review", "The forecast team's agent is checking its forecast."],
    ["propose", "The action agent is writing the ticket."],
    ["rules", "Code is checking the ticket against the rules."],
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
    expect(investigation).toHaveTextContent("All products: units sold fell from 14,973 in May 2013 to 9,662 in June 2013 (-5,311, -35.5%).");
    expect(screen.queryByRole("list", { name: "The specialist agents" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Show: Agents investigate" }));
    expect(screen.getByRole("list", { name: "The specialist agents" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Hide: Agents investigate" }));
    expect(screen.queryByRole("list", { name: "The specialist agents" })).not.toBeInTheDocument();
  });

  it("shows the whole finding while the forecast team's agent works", async () => {
    serve(caseAt(whole, "review"), boardAt(board, "review"));
    visit(address);
    expect(await step("Agents investigate")).toHaveTextContent(/units sold fell from 14,973.*By channel: Reseller -5,937/);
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

  it("says that the other team's agent gave no verdict, and why the case goes on", async () => {
    const why = "The demand agent did not answer, so the case goes on without its review.";
    const rows = board.rows.map((row) => (row.step === "review" ? { ...row, found: why } : row));
    serve({ ...whole, review: null }, { ...board, rows });
    visit(address);
    expect(await step("Forecast team's agent")).toHaveTextContent(`${why}`);
    expect(await step("Forecast team's agent")).toHaveTextContent("No verdict");
  });

  it("is not there for missing data", async () => {
    const gap = otherCases.live_data_gap;
    serve(gap, otherBoards.live_data_gap);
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
    [{ closed_as: "failed", finding: null, review: null, action: null, rules: [] }, /A step could not finish/],
    [{ closed_as: "dismissed" }, /it is no real change/],
    [{ closed_as: "not_decided" }, /Silence is never a yes/],
  ] as const)("%o says why no ticket was opened", async (more, words) => {
    serve(closed(more as Partial<Case>), boardAt(board, "propose"));
    visit(address);
    expect((await screen.findAllByText(words)).length).toBeGreaterThan(0);
    expect(screen.queryByRole("heading", { name: "Open the ticket" })).not.toBeInTheDocument();
  });

  it("a case that a daily limit stopped shows the service's sentence and no empty step", async () => {
    const limit = "Your replays for today are used up. They start again at 00:00 UTC.";
    const rows = boardAt(board, "close").rows.filter((row) => row.step === "open" || row.step === "close");
    serve(closed({ closed_as: "stopped_by_limit", finding: null, review: null, action: null, rules: [] }), { ...board, status: "close", rows: rows.map((row) => (row.step === "open" ? { ...row, found: limit } : row)) });
    visit(address);
    expect(await screen.findByText(`${limit} So the agents did not start.`, { selector: "[role=status]" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Agents investigate" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Forecast team's agent" })).not.toBeInTheDocument();
  });

  it("a case that nobody decided in time says so, with the ticket it proposed", async () => {
    serve(closed({ closed_as: "not_decided" }), { ...boardAt(board, "close"), rows: boardAt(board, "close").rows.filter((row) => row.step !== "act") });
    visit(address);
    const proposal = await step("Propose one ticket");
    expect(proposal).toHaveTextContent("Not decided");
    expect(within(proposal).getByRole("group", { name: "The ticket" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("a rejected ticket shows the person's reason", async () => {
    const one = otherCases.rejected;
    serve(one, otherBoards.rejected);
    visit(`/cases/${one.id}`);
    expect(await screen.findByText(/Reason: wrong emphasis/)).toBeInTheDocument();
  });
});

describe("the ticket's draft", () => {
  it("says calmly when code wrote the text, because the model's draft failed its check", async () => {
    const one = otherCases.draft_refused;
    serve(one, otherBoards.draft_refused);
    visit(`/cases/${one.id}`);
    expect(await screen.findByText("The model's draft was not used: it gave no usable reply. Code wrote this text from the facts.")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("the thumbs on the finding", () => {
  it("are there when the case is closed, and send the id of the case", async () => {
    const one = casesByStep.close;
    const service = serve(one, boardsByStep.close, { "POST /api/feedback": { id: "f-1" } });
    visit(`/cases/${one.id}`);
    const thumbs = await screen.findByRole("group", { name: "Was this finding helpful?" });
    await userEvent.click(within(thumbs).getByRole("button", { name: "Helpful" }));
    expect(service.sent.at(-1)).toEqual({ call: "POST /api/feedback", body: { signal: "thumb_up", subject: { kind: "case", id: one.id } } });
  });
});

describe("how the case ran", () => {
  it("names each agent's prompt with its hash, the release and the cost", async () => {
    serve(whole, board);
    visit(address);
    const facts = await step("How this case ran");
    await waitFor(() => expect(facts).toHaveTextContent("Investigationskill investigate-a-change @ 71df984613ec"));
    expect(facts).toHaveTextContent(`Actionticket @ ${whole.action!.prompt_hash}, ${whole.action!.model}`);
    expect(within(facts).getByRole("link", { name: "The investigation agent in Operations" })).toHaveAttribute("href", "/ops?agent=investigation");
    expect(facts).toHaveTextContent("release-abc1234");
    expect(facts).toHaveTextContent("$0.0062");
  });

  it("shows no hash of another release", async () => {
    serve({ ...whole, release: "release-older99" }, board);
    visit(address);
    const facts = await step("How this case ran");
    await waitFor(() => expect(facts).toHaveTextContent("prompt version not shown"));
    expect(facts).not.toHaveTextContent("71df984613ec");
  });
});
