// The demo path on the first screen: press, watch the cases appear, the first one opens in place.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { json } from "@/agui/mock";
import { boardsByStep, cases, casesByStep, replay } from "@/fixtures/tower";
import { boardAt, caseAt } from "@/fixtures/towerPath";
import { VISITOR, visit } from "@/test/app";
import { serve } from "@/tower/testkit";

afterEach(() => vi.unstubAllGlobals());

const whole = casesByStep.wait_for_person;
const RUN = "POST /api/tower/replay";
/** The run as the service lists it: all its cases have one opening time, and the biggest miss comes first. */
const asListed = { cases: [...cases.cases].sort((one, other) => Number(other.id === whole.id) - Number(one.id === whole.id)) };
const cardTitles = () => within(screen.getByRole("list", { name: "Cases" })).getAllByRole("button").map((card) => card.textContent);
const press = async (name: string) => userEvent.click(await screen.findByRole("button", { name }));

describe("the control room", () => {
  it("shows the drawing and the button, marked as a replay, before anything runs", async () => {
    serve();
    visit("/", VISITOR);
    expect(screen.getByRole("img", { name: /^How the work goes.*Nothing is at work now\.$/ })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Start a run" })).toHaveTextContent("Replay of sample data");
    expect(screen.queryByRole("button", { name: "Warm up before a demo" })).not.toBeInTheDocument();
  });

  it("starts a run, says what the code does, then opens the first case in place", async () => {
    const service = serve(caseAt(whole, "investigate"), boardAt(boardsByStep.wait_for_person, "investigate", ["sales"]), {
      [RUN]: replay, "GET /api/tower/cases": { cases: [] },
    });
    visit("/", VISITOR);
    await press("Run tonight's close");
    expect(await screen.findByText(/^Code is comparing June 2013 with its forecast/)).toBeInTheDocument();
    service.answers["GET /api/tower/cases"] = asListed;
    expect(await screen.findByRole("heading", { level: 2, name: whole.title }, { timeout: 3000 })).toBeInTheDocument();
    expect(cardTitles()).toHaveLength(5);
    expect(cardTitles()[0]).toContain(whole.title);
    expect(screen.getByRole("img", { name: /The work is at Investigate now/ })).toBeInTheDocument();
    expect(service.sent.find(({ call }) => call === RUN)?.body).toEqual({});
  });

  it("moves the open case's card together with the case, also after the list was read", async () => {
    const service = serve(whole, boardsByStep.wait_for_person, { "GET /api/tower/cases": asListed });
    visit(`/?run=${replay.run_id}`);
    await screen.findByRole("button", { name: "Approve" });
    expect(cardTitles()[0]).toContain("Needs a person");
    const closed = { ...whole, status: "close", closed_as: "rejected", decision: { decision: "reject", reason: null, by: "u:asha", at: "2026-12-29T09:30:00Z" } };
    service.answers[`POST /api/tower/cases/${whole.id}/decision`] = closed;
    service.answers[`GET /api/tower/cases/${whole.id}`] = closed;
    await press("Reject");
    await press("Reject this ticket");
    await waitFor(() => expect(cardTitles()[0]).toContain("Rejected"));
  });

  it("leads to the case that needs a person when the open one ended without a ticket", async () => {
    const quiet = { ...cases.cases.find((one) => one.id === whole.id)!, id: "C-0000000000", title: "All products together sold 10% under forecast in June 2013", status: "close" as const, closed_as: "no_action" as const };
    const board = { ...boardAt(boardsByStep.wait_for_person, "close"), case_id: quiet.id };
    serve(whole, boardsByStep.wait_for_person, {
      "GET /api/tower/cases": { cases: [quiet, ...asListed.cases] },
      [`GET /api/tower/cases/${quiet.id}`]: { ...caseAt(whole, "close"), id: quiet.id, title: quiet.title, closed_as: "no_action", action: null, rules: [] },
      [`GET /api/tower/cases/${quiet.id}/board`]: board,
    });
    visit(`/?run=${replay.run_id}`);
    expect(await screen.findByText(/Nothing stood out for a team to act on/, { selector: "[role=status]" })).toBeInTheDocument();
    await press("Open this case");
    expect(await screen.findByRole("button", { name: "Approve" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open this case" })).not.toBeInTheDocument();
  });

  it("says whose a replay is when its cases are not here", async () => {
    serve(undefined, undefined, { "GET /api/tower/cases": { cases: [] } });
    visit("/?run=r-somebody-else", VISITOR);
    expect(await screen.findByText(/^No case of this replay is here\. A replay is shown only to whoever started it/)).toBeInTheDocument();
  });

  it("opens another case when its card is pressed", async () => {
    serve(casesByStep.review, boardsByStep.review);
    visit("/");
    await userEvent.click(await screen.findByRole("button", { name: new RegExp(casesByStep.review.title) }));
    expect(await screen.findByRole("heading", { level: 2, name: casesByStep.review.title })).toBeInTheDocument();
  });

  it("shows the service's own sentence when today's replays are used up", async () => {
    const sentence = "Today's replays for visitors are used up. They start again at 00:00 UTC.";
    serve(undefined, undefined, { [RUN]: json({ error: "limit", message: sentence }, 429) });
    visit("/", VISITOR);
    await press("Run tonight's close");
    expect(await screen.findByText(sentence)).toBeInTheDocument();
  });

  it.each([
    ["the tower is off", "The control tower is switched off here."],
    ["there is nothing to replay", "There is no month with sales outside their forecast range to replay."],
  ])("shows the service's own sentence when %s", async (_when, sentence) => {
    serve(undefined, undefined, { [RUN]: json({ error: "not_now", message: sentence }, 409) });
    visit("/", VISITOR);
    await press("Run tonight's close");
    expect(await screen.findByRole("alert")).toHaveTextContent(sentence);
  });

  it("lets an approver warm the system up", async () => {
    const service = serve(undefined, undefined, { "POST /api/tower/warmup": replay });
    visit("/");
    await press("Warm up before a demo");
    expect(await screen.findByRole("heading", { name: "Replay of June 2013: the cases" })).toBeInTheDocument();
    expect(service.sent.some(({ call }) => call === "POST /api/tower/warmup")).toBe(true);
  });
});
