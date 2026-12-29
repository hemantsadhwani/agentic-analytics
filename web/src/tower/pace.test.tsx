// How often the page asks. The service takes two requests a second from everybody together, so these
// numbers decide whether a demo runs without a refused request.
import { act, fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { json } from "@/agui/mock";
import { agents, boardsByStep, cases, casesByStep, replay, summary } from "@/fixtures/tower";
import { boardAt, caseAt } from "@/fixtures/towerPath";
import { visit } from "@/test/app";
import { TOO_MANY } from "@/words";
import { serve, tooMany, type Service } from "./testkit";

const whole = casesByStep.wait_for_person;
const wholeBoard = boardsByStep.wait_for_person;
const CASE = `GET /api/tower/cases/${whole.id}`;
const BOARD = `${CASE}/board`;
const LIST = "GET /api/tower/cases";
const DROPPED = /^The connection dropped/;

/** Lets `seconds` pass, a tenth at a time, so each answer reaches the page before the next look. */
async function pass(seconds: number) {
  for (let tenth = 0; tenth < seconds * 10; tenth++) await act(() => vi.advanceTimersByTimeAsync(100));
}
/** The case and its board from now on. */
function move(service: Service, status: Parameters<typeof caseAt>[1], working: string[] = []) {
  service.answers[CASE] = caseAt(whole, status);
  service.answers[BOARD] = boardAt(wholeBoard, status, working);
  const line = { ...cases.cases.find((one) => one.id === whole.id)!, status };
  service.answers[LIST] = { cases: [line] };
}
const asked = (service: Service, call: string) => service.sent.filter((one) => one.call === call).length;

/** The control room, following a case whose agents are at work. */
async function followed(): Promise<Service> {
  const service = serve();
  move(service, "investigate", ["sales"]);
  visit(`/?run=${replay.run_id}`);
  await pass(1);
  expect(screen.getByText("One agent is still working: Sales analyst.")).toBeInTheDocument();
  return service;
}

beforeEach(() => void vi.useFakeTimers());
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("how many requests a followed run costs", () => {
  it("at most 36 in the 30 seconds after the button, through every step, and none once the case rests", async () => {
    const service = serve(undefined, undefined, { "POST /api/tower/replay": replay, [LIST]: { cases: [] } });
    visit("/");
    await pass(1);
    service.sent.length = 0;
    fireEvent.click(screen.getByRole("button", { name: "Run tonight's close" }));
    await pass(2);
    move(service, "open");
    await pass(2);
    move(service, "investigate", ["sales", "forecast", "documents"]);
    await pass(4);
    move(service, "investigate", ["sales"]);
    await pass(4);
    move(service, "review");
    await pass(8);
    move(service, "propose");
    await pass(3);
    move(service, "rules");
    await pass(2);
    move(service, "wait_for_person");
    await pass(5);
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();
    expect(service.sent.length).toBeLessThanOrEqual(36);

    service.sent.length = 0;
    await pass(60);
    expect(service.sent).toEqual([]);
  });

  it("the tiles are right at the end, also when every case rested before the page saw it run", async () => {
    const service = serve(undefined, undefined, { "POST /api/tower/replay": replay, "GET /api/tower/summary": { ...summary, approvals_waiting: 0 }, [LIST]: { cases: [] } });
    visit("/");
    await pass(1);
    fireEvent.click(screen.getByRole("button", { name: "Run tonight's close" }));
    await pass(1);
    move(service, "wait_for_person");
    service.answers["GET /api/tower/summary"] = { ...summary, approvals_waiting: 7 };
    await pass(3);
    expect(screen.getByText("Approvals waiting").parentElement).toHaveTextContent("7");
  });

  it("about one a second while the agents work", async () => {
    const service = await followed();
    service.sent.length = 0;
    await pass(30);
    expect(service.sent.length).toBeLessThanOrEqual(30);
    expect(asked(service, CASE)).toBe(0); // the board drives the case
  });
});

describe("when the front door has no time (429)", () => {
  it("the page waits longer each time, says nothing, and goes on by itself", async () => {
    const service = await followed();
    service.answers[BOARD] = tooMany();
    service.sent.length = 0;
    await pass(30);
    expect(asked(service, BOARD)).toBeLessThanOrEqual(6); // after 2, 4, 8 and 8 seconds, not every 1.5
    expect(screen.getByText("One agent is still working: Sales analyst.")).toBeInTheDocument();
    expect(screen.queryByText(DROPPED)).not.toBeInTheDocument();
    expect(screen.queryByText(/Too Many Requests/)).not.toBeInTheDocument();

    move(service, "review");
    await pass(8);
    expect(screen.getByText("The forecast team's agent is checking its forecast.")).toBeInTheDocument();
    service.sent.length = 0;
    await pass(6);
    expect(asked(service, BOARD)).toBeGreaterThanOrEqual(3); // back to the normal pace
  });

  it("a first look waits too, and never ends in an error", async () => {
    const service = serve(undefined, undefined, { [LIST]: tooMany() });
    visit("/");
    await pass(5);
    expect(screen.getByText("Loading the cases…")).toBeInTheDocument();
    service.answers[LIST] = cases;
    await pass(5);
    expect(screen.getByRole("list", { name: "Cases" })).toBeInTheDocument();
  });

  it("a press that is refused gets a plain sentence", async () => {
    serve(undefined, undefined, { "POST /api/tower/replay": tooMany() });
    visit("/");
    fireEvent.click(screen.getByRole("button", { name: "Run tonight's close" }));
    await pass(1);
    expect(screen.getByRole("alert")).toHaveTextContent(TOO_MANY);
  });

  it("the prompt versions of a finished case appear as soon as the service answers", async () => {
    const service = serve({ ...casesByStep.close, release: agents.release }, boardsByStep.close, { "GET /api/agents": tooMany() });
    visit(`/?case=${casesByStep.close.id}`);
    await pass(1);
    const ran = screen.getByRole("region", { name: "How this case ran" });
    expect(ran).not.toHaveTextContent("not shown");
    service.answers["GET /api/agents"] = agents;
    await pass(4);
    expect(ran).toHaveTextContent(/skill investigate-a-change @ [0-9a-f]{12}/);
    expect(ran).toHaveTextContent(/note @ [0-9a-f]{12}/);
  });
});

describe("when looks fail for another reason", () => {
  it.each([
    ["the service is down", () => Promise.resolve(json({ message: "Service Unavailable" }, 503))],
    ["this computer is offline", () => Promise.reject(new TypeError("offline"))],
  ])("because %s: one lost look says nothing, several in a row say that the connection dropped", async (_why, lost) => {
    const service = await followed();
    const answers = globalThis.fetch;
    vi.stubGlobal("fetch", lost);
    await pass(2.5);
    expect(screen.queryByText(DROPPED)).not.toBeInTheDocument();
    await pass(7);
    expect(screen.getByText(DROPPED)).toBeInTheDocument();
    expect(screen.getByText("One agent is still working: Sales analyst.")).toBeInTheDocument();
    expect(screen.queryByText(/Service Unavailable/)).not.toBeInTheDocument();

    vi.stubGlobal("fetch", answers);
    move(service, "review");
    await pass(8);
    expect(screen.queryByText(DROPPED)).not.toBeInTheDocument();
    expect(screen.getByText("The forecast team's agent is checking its forecast.")).toBeInTheDocument();
  });
});
