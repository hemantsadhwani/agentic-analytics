// The parts of the one drawing, and which of them a case has been through. One case at a time.
import type { Case, Step } from "@/api/tower";
import type { Doer } from "./Who";

export type PartName = "watch" | "case" | "investigate" | "demand" | "action" | "ticket" | "improve";
export type PartState = "idle" | "now" | "done" | "skipped" | "failed";
export type Part = { name: PartName; title: string; who: Doer; does: string[] };

export const PARTS: Part[] = [
  { name: "watch", title: "Watch", who: "code", does: ["compares sales", "with the forecast"] },
  { name: "case", title: "Case", who: "code", does: ["one case for each", "real change"] },
  { name: "investigate", title: "Investigate", who: "agents", does: ["4 agents at once,", "code checks them"] },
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

type Worker = "investigate" | "demand" | "action" | "ticket";

/** The parts that leave a result on the case, in order. Missing data is no question for the forecast team. */
const workersOf = (one: Case): Worker[] => (one.kind === "data_gap" ? ["investigate", "action", "ticket"] : ["investigate", "demand", "action", "ticket"]);

/** What each part has done for this case. In a closed case the parts without a result were skipped; when
 *  a step failed, it was the first of them. */
export function partStates(one: Case): Record<PartName, PartState> {
  const results = { investigate: one.finding, demand: one.review, action: one.action, ticket: one.ticket };
  const open = one.closed_as ? "skipped" : "idle";
  const states: Record<PartName, PartState> = { ...NOTHING_YET, watch: "done", case: "done", demand: "skipped" };
  for (const name of workersOf(one)) states[name] = results[name] ? "done" : open;
  const now = PART_OF_STEP[one.status];
  if (now) states[now] = "now";
  const broken = workersOf(one).find((name) => !results[name]);
  if (one.closed_as === "failed" && broken) states[broken] = "failed";
  return states;
}
