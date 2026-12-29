// The plain rules behind the case view: which part of the drawing is lit, when the check runs, the words.
import { describe, expect, it } from "vitest";
import { boardsByStep, casesByStep, otherCases } from "@/fixtures/tower";
import { boardAfterYes, boardAt, boardWithFailed, caseAt, notAsked } from "@/fixtures/towerPath";
import { monthName, ownerName, statusOf } from "@/words";
import { mondayOf } from "./FeedbackLine";
import { partStates } from "./parts";
import { targetOf } from "./follow";
import { nowSentence } from "./now";
import { checkState, currentStep, laneOf, specialists, stageOf, ticketStage } from "./stages";
import { atRest } from "./useTower";

const waiting = casesByStep.wait_for_person;
const board = boardsByStep.wait_for_person;
const NOT_OPENED = "The ticket could not be opened yet. The yes is kept: send it again in two minutes.";
/** An approver said yes, and the second run has not begun. */
const decided = { ...waiting, decision: { decision: "approve" as const, reason: null, by: "u:asha", at: "2026-12-29T09:30:00Z", edited_title: null, edited_body: null } };
const acting = { ...decided, status: "act" as const };
const failed = { ...caseAt(waiting, "close"), closed_as: "failed" as const, finding: null, review: null, action: null, rules: [] };

describe("the drawing", () => {
  it.each([
    ["open", "case"], ["investigate", "investigate"], ["review", "demand"], ["propose", "action"],
    ["rules", "action"], ["wait_for_person", "action"], ["act", "ticket"],
  ] as const)("a case at %s lights up %s, and only that", (step, part) => {
    const states = partStates(casesByStep[step], boardsByStep[step]);
    expect(Object.entries(states).filter(([, state]) => state === "now")).toEqual([[part, "now"]]);
  });

  it("a closed case lights up nothing", () => {
    expect(partStates(casesByStep.close, boardsByStep.close)).toMatchObject({ investigate: "done", demand: "done", action: "done", ticket: "done", improve: "idle" });
  });

  it("a case that needed no ticket went past the last two parts", () => {
    expect(partStates(otherCases.no_action, null)).toMatchObject({ demand: "done", action: "skipped", ticket: "skipped" });
  });

  it("a failed case shows where it broke", () => {
    const at = (step: "open" | "investigate" | "propose") => partStates(failed, boardWithFailed(board, step, "This step failed."));
    expect(at("open")).toMatchObject({ case: "failed", investigate: "skipped", ticket: "skipped" });
    expect(at("investigate")).toMatchObject({ case: "done", investigate: "failed", action: "skipped" });
    expect(at("propose")).toMatchObject({ action: "failed", ticket: "skipped" });
  });

  it("missing data is no question for the forecast team", () => {
    expect(partStates(otherCases.live_data_gap, null)).toMatchObject({ demand: "skipped", action: "now" });
  });

  it("the forecast team is skipped when its agent gave no verdict", () => {
    expect(partStates({ ...waiting, review: null }, board)).toMatchObject({ demand: "skipped", action: "now" });
  });

  it("is at the ticket from the yes on, and says when it could not be opened", () => {
    expect(partStates(decided, boardAfterYes(board))).toMatchObject({ action: "done", ticket: "now" });
    expect(partStates(acting, boardWithFailed(boardAt(board, "act"), "act", NOT_OPENED))).toMatchObject({ action: "done", ticket: "failed" });
  });
});

describe("the code check", () => {
  const one = caseAt(waiting, "investigate");
  it("starts when no specialist works any more, also when one was not asked", () => {
    expect(checkState(one, boardAt(board, "investigate", ["sales"]))).toBe("idle");
    expect(checkState(one, boardAt(board, "investigate"))).toBe("active");
    expect(checkState(one, notAsked(boardAt(board, "investigate"), "relationships"))).toBe("active");
    expect(checkState(waiting, board)).toBe("done");
  });
  it("has nothing to check when the investigation failed", () => {
    const rows = boardAt(board, "investigate").rows.map((row) => (row.step === "investigate" && !row.specialist ? { ...row, state: "failed" as const } : row));
    expect(checkState({ ...one, status: "close", closed_as: "failed" }, { ...board, rows })).toBe("unused");
  });
});

describe("a specialist", () => {
  it("that was not asked is not shown as done", () => {
    const lanes = specialists(notAsked(board, "relationships")).map((row) => [row.specialist, laneOf(row, false)]);
    expect(lanes).toEqual([["sales", "done"], ["forecast", "done"], ["documents", "done"], ["relationships", "unused"]]);
  });
});

describe("after the approver's yes", () => {
  it("the page keeps looking until the ticket is open", () => {
    expect([waiting, decided, acting, casesByStep.close].map(atRest)).toEqual([true, false, false, true]);
  });
  it("the ticket step is at work, before the second run has begun", () => {
    expect(ticketStage(waiting, board).state).toBe("idle");
    expect(ticketStage(decided, boardAfterYes(board)).state).toBe("active");
    expect(currentStep(decided, boardAfterYes(board))).toBe("ticket");
    expect(statusOf(decided).text).toBe("Opening ticket");
    expect(nowSentence(decided, boardAfterYes(board))).toBe("The person said yes. The ticket tool is opening the ticket.");
  });
  it("a ticket that could not be opened is said, and the yes stays", () => {
    const broken = boardWithFailed(boardAt(board, "act"), "act", NOT_OPENED);
    expect(ticketStage(acting, broken)).toMatchObject({ state: "failed", row: { found: NOT_OPENED } });
    expect(nowSentence(acting, broken)).toBe("The person said yes, but the ticket is not open yet.");
  });
});

describe("how far a step is", () => {
  it("is not needed when the board has no row for it", () => {
    const withoutReview = { ...board, rows: board.rows.filter((row) => row.step !== "review") };
    expect(stageOf(waiting, withoutReview, "review").state).toBe("unused");
  });
  it("is not needed when a closed case never came to it", () => {
    expect(stageOf(otherCases.no_action, boardAt(board, "propose"), "act").state).toBe("unused");
  });
  it("has stopped when the case closed while it worked", () => {
    expect(stageOf(otherCases.no_action, boardAt(board, "act"), "act").state).toBe("stopped");
  });
  it("comes from the case itself while there is no board", () => {
    expect(["investigate", "wait_for_person", "act"].map((step) => stageOf(waiting, null, step as "act").state)).toEqual(["done", "active", "idle"]);
  });
});

describe("the step that is open", () => {
  it.each([
    ["investigate", "investigate"], ["review", "review"], ["propose", "decide"], ["wait_for_person", "decide"], ["act", "ticket"], ["close", "ticket"],
  ] as const)("at %s it is %s", (status, step) => expect(currentStep(casesByStep[status], boardsByStep[status])).toBe(step));
  it("is the decision when the case ended without a ticket", () => {
    expect(currentStep(otherCases.rejected, null)).toBe("decide");
    expect(currentStep(otherCases.no_action, null)).toBe("decide");
  });
  it("is the one that broke in a failed case", () => {
    const at = (step: "open" | "investigate" | "rules") => currentStep(failed, boardWithFailed(board, step, "This step failed."));
    expect([at("open"), at("investigate"), at("rules")]).toEqual(["decide", "investigate", "decide"]);
  });
});

describe("where the view goes", () => {
  const stops = [300, 480, 600]; // the drawing, the cards, the case's heading
  const step = (top: number, bottom: number, alsoBottom = bottom) => ({ stops, top, bottom, alsoBottom });
  it("shows as much above the step as fits", () => {
    expect(targetOf(step(800, 1000), 700)).toBe(300);
    expect(targetOf(step(800, 1150), 700)).toBe(480);
    expect(targetOf(step(800, 1290), 700)).toBe(600);
  });
  it("shows what follows the step only when that fits too", () => {
    expect(targetOf(step(800, 1000, 1290), 700)).toBe(600);
    expect(targetOf(step(800, 1000, 1400), 700)).toBe(300);
  });
  it("shows a step that is too tall from its top", () => expect(targetOf(step(800, 2000), 700)).toBe(800));
});

describe("the words", () => {
  it("names a ticket's team and place", () => {
    expect(ownerName("sales-manager/united-kingdom")).toBe("Sales manager, United Kingdom");
    expect(ownerName("sales-manager/all-regions")).toBe("Sales manager, all regions");
    expect(ownerName("demand-planning")).toBe("Demand planning");
  });
  it("names a month", () => expect(monthName("2013-06")).toBe("June 2013"));
  it("says how many agents work and who they are", () => {
    const now = (working: string[]) => nowSentence(caseAt(waiting, "investigate"), boardAt(board, "investigate", working));
    expect(now(["sales", "forecast", "documents"])).toBe("3 agents are working at the same time: Sales analyst, Forecast analyst and Document researcher.");
    expect(now(["sales"])).toBe("One agent is still working: Sales analyst.");
    expect(now([])).toBe("The agents have reported. Code checks every number before the finding is shown.");
  });
  it("says which limit stopped a case before it began", () => {
    const limit = "Today's replays for visitors are used up. They start again at 00:00 UTC.";
    expect(nowSentence(failed, boardWithFailed(board, "open", limit))).toBe(`${limit} So the agents did not start.`);
  });
  it("finds the Monday of a week, also from a Sunday", () => {
    expect(mondayOf(new Date("2026-12-29T10:00:00Z"))).toBe("2026-12-28");
    expect(mondayOf(new Date("2027-01-03T10:00:00Z"))).toBe("2026-12-28");
  });
});
