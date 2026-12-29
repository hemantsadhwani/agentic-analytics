// The parts of the one drawing, and which of them a case has been through. One case at a time.
import type { Board, Case, Step } from "@/api/tower";
import { brokenRow, isPast, saidYes } from "./stages";
import type { Doer } from "./Who";

export type PartName = "watch" | "case" | "investigate" | "demand" | "action" | "ticket" | "improve";
export type PartState = "idle" | "now" | "done" | "skipped" | "failed";
export type Part = { name: PartName; title: string; who: Doer; does: string[] };

export const PARTS: Part[] = [
  { name: "watch", title: "Watch", who: "code", does: ["compares sales", "with the forecast"] },
  { name: "case", title: "Case", who: "code", does: ["one case for each", "real change"] },
  { name: "investigate", title: "Investigate", who: "agents", does: ["up to 4 agents,", "code checks them"] },
  { name: "demand", title: "Demand agent", who: "other", does: ["is the forecast", "still good?"] },
  { name: "action", title: "Action", who: "person", does: ["agent drafts,", "code checks rules"] },
  { name: "ticket", title: "Ticket", who: "tool", does: ["opened in the", "ticket system"] },
  { name: "improve", title: "Improve", who: "agents", does: ["feedback becomes", "tests and fixes"] },
];

const PART_OF_STEP: Record<Step, PartName | null> = {
  open: "case",
  investigate: "investigate",
  review: "demand",
  propose: "action",
  rules: "action",
  wait_for_person: "action",
  act: "ticket",
  close: null,
};

const NOTHING_YET: Record<PartName, PartState> = {
  watch: "idle", case: "idle", investigate: "idle", demand: "idle", action: "idle", ticket: "idle", improve: "idle",
};

/** Before a case is open: only the watcher may be at work. */
export const watching = (now: boolean): Record<PartName, PartState> => ({ ...NOTHING_YET, watch: now ? "now" : "idle" });

/** The parts that leave a result on the case, each with its last step before the result is there. */
const RESULTS: [part: PartName, step: Step, result: (one: Case) => unknown][] = [
  ["investigate", "investigate", (one) => one.finding],
  ["demand", "review", (one) => one.review],
  ["action", "wait_for_person", (one) => one.action],
  ["ticket", "act", (one) => one.ticket],
];

/** What each part has done for this case. A part that the case went past without a result was skipped. */
export function partStates(one: Case, board: Board | null): Record<PartName, PartState> {
  const states: Record<PartName, PartState> = { ...NOTHING_YET, watch: "done", case: "done" };
  for (const [part, step, result] of RESULTS) {
    if (result(one)) states[part] = "done";
    else if (isPast(one, step)) states[part] = "skipped";
  }
  if (one.kind === "data_gap") states.demand = "skipped"; // missing data is no question for the forecast team
  const now = saidYes(one) && !one.closed_as ? "ticket" : PART_OF_STEP[one.status];
  if (now) states[now] = "now";
  const broken = brokenRow(board);
  const brokenPart = broken ? PART_OF_STEP[broken.step] : null;
  if (brokenPart && !one.ticket) states[brokenPart] = "failed";
  return states;
}
