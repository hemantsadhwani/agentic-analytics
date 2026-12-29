// The service sends codes; these are their plain words. A code without words is shown as it came.
import type { AgentCard, AuditRow, ProposedAction, Quality, RuleResult } from "@/api/tower";
import type { Tone } from "@agentic/console-kit/status-pill";

type Manifest = AgentCard["manifest"];
export type Pattern = Manifest["pattern"][number];
export type HowTheyTalk = Manifest["talks_to"][number]["how"];
export type Signal = Quality["feedback"][number]["signal"];

const spaced = (code: string) => code.replaceAll(/[_-]/g, " ");
const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

/** An agent's folder name in words: "sales_chat" is "Sales chat". */
export const agentName = (folder: string) => capital(spaced(folder));

/** Who gets a ticket: "sales-manager/all-regions" is "Sales manager, all regions". */
export const ownerName = (owner: string) => capital(spaced(owner).replace("/", ", "));

/** A share as a percent: 0.93 is "93%". Another way to write the same number, never a new one. */
export const percent = (share: number) => `${Number((share * 100).toFixed(1))}%`;

export const TICKET_KIND: Record<ProposedAction["kind"], string> = {
  data_gap: "Missing data",
  model_review: "Forecast model review",
  sales_change: "Sales change",
};

export const RULE: Record<RuleResult["rule"], string> = {
  allowed_kind: "Allowed kind of ticket",
  allowed_owner: "Known owner",
  one_ticket_per_case: "Only ticket for this case",
  daily_cap: "Within the daily limit",
  no_personal_data: "No personal data",
  safe_text: "Safe text",
};

export const DECISION: Record<AuditRow["decision"], { words: string; tone: Tone }> = {
  approve: { words: "Approved", tone: "good" },
  edit: { words: "Edited and approved", tone: "good" },
  reject: { words: "Rejected", tone: "bad" },
  dismiss: { words: "Dismissed", tone: "neutral" },
  outcome: { words: "Ticket closed", tone: "info" },
};

const REASON: Record<string, string> = {
  wrong_emphasis: "The wrong point stood out",
  wording: "The wording was not right",
  hedging: "Too many vague words",
  too_long: "Too long",
  missing_point: "An important point was missing",
  not_a_real_change: "Not a real change",
  cause_confirmed: "The cause was confirmed",
  not_the_cause: "It was not the cause",
  no_action_needed: "No action was needed",
};

/** Why somebody decided so. An approval needs no reason; a rejection may come without one. */
export function reasonFor(row: Pick<AuditRow, "decision" | "reason">): string {
  if (row.reason) return REASON[row.reason] ?? capital(spaced(row.reason));
  return row.decision === "approve" ? "No reason needed" : "No reason given";
}

export const SIGNAL: Record<Signal, string> = {
  approve: "Approved",
  reject: "Rejected",
  edit: "Edited",
  dismiss: "Dismissed",
  thumb_up: "Thumb up",
  thumb_down: "Thumb down",
  correction: "Corrected",
  check_failed: "Check failed",
  repair_used: "Repaired once",
  refused: "Refused",
  limit_hit: "Limit reached",
  outcome: "Ticket outcome",
};

/** Why an agent works this way (ADR-0045). */
export const WHY_PATTERN: Record<Pattern, string> = {
  "code or a template": "There is one right answer, so code gives it without a model.",
  routing: "Each question first goes to the one path that can answer it.",
  "prompt chain": "The steps are known before it runs, so code fixes their order.",
  "parallel workflow": "The checks do not need each other, so they run at the same time.",
  "evaluator and repair": "Code checks the result and sends bad work back once.",
  "plan-and-execute": "When the path is not known, a model writes a plan and the workers carry it out.",
  ReAct: "The next step depends on the last result, so a model works in a short loop with a limit.",
};

/** How an agent talks to somebody, and what the word means. */
export const TALKS: Record<HowTheyTalk, { name: string; means: string }> = {
  state: { name: "shared state", means: "typed data inside one team" },
  mcp: { name: "MCP", means: "the standard way to call a tool server" },
  a2a: { name: "A2A", means: "the standard way to ask another team's agent" },
  files: { name: "files", means: "a file that one side writes and the other reads" },
};
