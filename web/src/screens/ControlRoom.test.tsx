// The demo path on the first screen: press, watch the cases appear, the first one opens in place.
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { json } from "@/agui/mock";
import { boardsByStep, cases, casesByStep, replay } from "@/fixtures/tower";
import { boardAt, caseAt } from "@/fixtures/towerPath";
import { VISITOR, serve, visit } from "@/tower/testkit";

afterEach(() => vi.unstubAllGlobals());

const whole = casesByStep.wait_for_person;
const RUN = "POST /api/tower/replay";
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
    service.answers["GET /api/tower/cases"] = cases;
    expect(await screen.findByRole("heading", { level: 2, name: whole.title }, { timeout: 3000 })).toBeInTheDocument();
    expect(cardTitles()).toHaveLength(5);
    expect(cardTitles()[0]).toContain(whole.title);
    expect(screen.getByRole("img", { name: /The work is at Investigate now/ })).toBeInTheDocument();
    expect(service.sent.find(({ call }) => call === RUN)?.body).toEqual({});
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

  it("lets an approver warm the system up", async () => {
    const service = serve(undefined, undefined, { "POST /api/tower/warmup": replay });
    visit("/");
    await press("Warm up before a demo");
    expect(await screen.findByRole("heading", { name: "Replay of June 2013: the cases" })).toBeInTheDocument();
    expect(service.sent.some(({ call }) => call === "POST /api/tower/warmup")).toBe(true);
  });
});
