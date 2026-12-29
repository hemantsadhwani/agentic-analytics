// The plain rules behind the case view: which part of the drawing is lit, when the check runs, the words.
import { describe, expect, it } from "vitest";
import { boardsByStep, casesByStep, otherCases } from "@/fixtures/tower";
import { boardAt, caseAt } from "@/fixtures/towerPath";
import { mondayOf } from "./FeedbackLine";
import { partStates } from "./parts";
import { checkState, stageOf } from "./stages";
import { monthName, nowSentence, ownerName } from "./words";

const waiting = casesByStep.wait_for_person;
const board = boardsByStep.wait_for_person;

describe("the drawing", () => {
  it.each([
    ["open", "case"], ["investigate", "investigate"], ["review", "demand"], ["propose", "action"],
    ["rules", "action"], ["wait_for_person", "action"], ["act", "ticket"],
  ] as const)("a case at %s lights up %s, and only that", (step, part) => {
    const states = partStates(casesByStep[step]);
    expect(Object.entries(states).filter(([, state]) => state === "now")).toEqual([[part, "now"]]);
  });

  it("a closed case lights up nothing", () => {
    expect(partStates(casesByStep.close)).toMatchObject({ investigate: "done", demand: "done", action: "done", ticket: "done", improve: "idle" });
  });

  it("a case that needed no ticket went past the last two parts", () => {
    expect(partStates(otherCases.no_action)).toMatchObject({ demand: "done", action: "skipped", ticket: "skipped" });
  });

  it("a failed case shows where it broke", () => {
    const failed = { ...caseAt(waiting, "close"), closed_as: "failed" as const, review: null, action: null };
    expect(partStates(failed)).toMatchObject({ investigate: "done", demand: "failed", action: "skipped", ticket: "skipped" });
    expect(partStates({ ...failed, kind: "data_gap" })).toMatchObject({ demand: "skipped", action: "failed" });
  });

  it("missing data is no question for the forecast team", () => {
    expect(partStates(otherCases.live_data_gap)).toMatchObject({ demand: "skipped", action: "now" });
  });
});

describe("the code check", () => {
  const one = caseAt(waiting, "investigate");
  it("starts only when every specialist has reported", () => {
    expect(checkState(one, boardAt(board, "investigate", ["sales"]))).toBe("idle");
    expect(checkState(one, boardAt(board, "investigate"))).toBe("active");
    expect(checkState(waiting, board)).toBe("done");
  });
  it("has nothing to check when the investigation failed", () => {
    const rows = boardAt(board, "investigate").rows.map((row) => (row.step === "investigate" && !row.specialist ? { ...row, state: "failed" as const } : row));
    expect(checkState({ ...one, status: "close", closed_as: "failed" }, { ...board, rows })).toBe("unused");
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
  it("uses the board's own words when the step at work failed", () => {
    const rows = boardAt(board, "act").rows.map((row) => (row.step === "act" ? { ...row, state: "failed" as const, found: "Jira did not answer." } : row));
    expect(nowSentence(casesByStep.act, { ...board, rows })).toBe("Jira did not answer.");
  });
  it("finds the Monday of a week, also from a Sunday", () => {
    expect(mondayOf(new Date("2026-12-29T10:00:00Z"))).toBe("2026-12-28");
    expect(mondayOf(new Date("2027-01-03T10:00:00Z"))).toBe("2026-12-28");
  });
});
