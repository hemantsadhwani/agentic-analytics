// Which agents worked on one row of Operations.
import type { OpsRow } from "./types";

/** The agent of each step of a case (AGENT_OF_ROUTE in core/ops.py). Such a step may need no model call, and then
 *  its row names no prompt and no agent. */
const AGENT_OF_STEP: Record<string, string> = { case_investigate: "investigation", case_review: "demand_agent", case_propose: "action" };

/** Every agent that worked on this row, each once. */
export function agentsOf({ route, calls_by_prompt }: OpsRow): string[] {
  const own = AGENT_OF_STEP[route];
  return [...new Set([...(own ? [own] : []), ...calls_by_prompt.map((calls) => calls.agent)])];
}
