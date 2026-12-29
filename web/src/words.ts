// The one home of the plain words for every code the service sends about cases, tickets, decisions and
// agents. A list, a board, a table and a chart name the same thing the same way. A code without words is
// shown as it came.
import type { Tone } from "@agentic/console-kit/status-pill";
import type { AgentCard, AuditRow, Case, CaseDecision, Outcome, ProposedAction, Quality, Review, RuleResult, Step } from "@/api/tower";

type Named = { text: string; tone: Tone };
type Ending = NonNullable<Case["closed_as"]>;
type Manifest = AgentCard["manifest"];
type Pattern = Manifest["pattern"][number];
type HowTheyTalk = Manifest["talks_to"][number]["how"];
export type Reason = NonNullable<CaseDecision["reason"]>;
export type Signal = Quality["feedback"][number]["signal"];

const spaced = (code: string) => code.replaceAll(/[-_]/g, " ");
const capital = (words: string) => words.charAt(0).toUpperCase() + words.slice(1);

/** For a press that the service had no time for. Looks that the page makes by itself just wait and ask again. */
export const TOO_MANY = "The service is busy just now. Wait a few seconds, then press again.";

// --- where a case is, and how it ended ------------------------------------------------------------------

const STEPS: Record<Step, Named> = {
  open: { text: "Just opened", tone: "busy" },
  investigate: { text: "Investigating", tone: "busy" },
  review: { text: "In review", tone: "busy" },
  propose: { text: "Writing ticket", tone: "busy" },
  rules: { text: "Checking rules", tone: "busy" },
  wait_for_person: { text: "Needs a person", tone: "warn" },
  act: { text: "Opening ticket", tone: "busy" },
  close: { text: "Closed", tone: "neutral" },
};

const ENDINGS: Record<Ending, Named & { why: string }> = {
  ticket_opened: { text: "Ticket opened", tone: "good", why: "A person said yes, and the ticket was opened." },
  no_action: { text: "No action needed", tone: "neutral", why: "Nothing stood out for a team to act on, so no ticket was written." },
  refused_by_rules: { text: "Refused by rules", tone: "bad", why: "Code refused the ticket, so no person was asked and nothing was sent." },
  rejected: { text: "Rejected", tone: "neutral", why: "A person said no. Nothing was sent." },
  dismissed: { text: "Dismissed", tone: "neutral", why: "An approver closed the case: it is no real change." },
  not_decided: { text: "Not decided", tone: "neutral", why: "Nobody decided in time, or a newer replay took its place. Silence is never a yes." },
  stopped_by_limit: { text: "Stopped by a limit", tone: "neutral", why: "A limit was reached, so the agents did not start. Nothing is broken." },
  failed: { text: "Failed", tone: "bad", why: "A step could not finish, so the case closed without a ticket." },
};

/** A yes that has opened no ticket yet. A list cannot say more: only the open case's board knows whether the
 *  ticket tool is still at work. */
const YES_KEPT: Named = { text: "Approved, no ticket yet", tone: "warn" };

/** Where a case is, in a few words with their tone. After a yes, it no longer needs a person. */
export function statusOf(one: Pick<Case, "status" | "closed_as" | "decision"> & { yes_kept?: boolean }): Named {
  if (one.closed_as) return ENDINGS[one.closed_as];
  if (one.yes_kept) return YES_KEPT;
  return STEPS[one.status === "wait_for_person" && one.decision ? "act" : one.status];
}

/** Why a closed case ended the way it did, in one or two sentences. */
export const whyClosed = (ending: Ending): string => ENDINGS[ending].why;

/** The demand agent's verdict: its words, and what they mean for this case. */
export const VERDICTS: Record<Review["verdict"], { text: string; meaning: string }> = {
  keep: { text: "Keep the forecast", meaning: "One month like this is no reason to change it." },
  watch: { text: "Watch this series", meaning: "The forecast stays, and its next months get a closer look." },
  re_evaluate: { text: "Raise it at the next model review", meaning: "The forecast itself may be wrong. That team's own planner signs before anything changes there." },
};

// --- the ticket, its rules and the decision ---------------------------------------------------------------

export const TICKET_KIND: Record<ProposedAction["kind"], string> = {
  data_gap: "Missing data",
  model_review: "Forecast model review",
  sales_change: "Sales change",
};

/** Who a ticket is for: "sales-manager/united-kingdom" is "Sales manager, United Kingdom". */
export function ownerName(owner: string): string {
  const [team = "", place] = owner.split("/");
  const name = capital(spaced(team));
  if (place === "all-regions") return `${name}, all regions`;
  return place ? `${name}, ${spaced(place).split(" ").map(capital).join(" ")}` : name;
}

export const RULES: Record<RuleResult["rule"], string> = {
  allowed_kind: "This kind of ticket is allowed",
  allowed_owner: "The team is on the list",
  one_ticket_per_case: "Only one ticket for this case",
  daily_cap: "Under today's ticket limit",
  no_personal_data: "No personal data",
  safe_text: "The text is safe to send",
};

export const DECISIONS: Record<AuditRow["decision"], Named> = {
  approve: { text: "Approved", tone: "good" },
  edit: { text: "Approved with changes", tone: "good" },
  reject: { text: "Rejected", tone: "bad" },
  dismiss: { text: "Dismissed", tone: "neutral" },
  outcome: { text: "Ticket closed", tone: "info" },
};

/** Why an approver changed or rejected a ticket: the codes they can pick from. */
export const REASONS: Record<Reason, string> = {
  wrong_fact: "A fact is wrong",
  wrong_emphasis: "Wrong emphasis",
  wording: "Wording",
  hedging: "Not clear enough",
  too_long: "Too long",
  missing_point: "A point is missing",
};

export const OUTCOMES: Record<Outcome, string> = {
  cause_confirmed: "The cause was confirmed",
  not_the_cause: "It was not the cause",
  no_action_needed: "No action was needed",
};

const AUDIT_REASONS: Record<string, string> = { ...REASONS, ...OUTCOMES, not_a_real_change: "It is no real change" };

/** Why somebody decided so. An approval needs no reason; a rejection may come without one. */
export function reasonFor(row: Pick<AuditRow, "decision" | "reason">): string {
  if (row.reason) return AUDIT_REASONS[row.reason] ?? capital(spaced(row.reason));
  return row.decision === "approve" ? "No reason needed" : "No reason given";
}

// --- facts and months ---------------------------------------------------------------------------------------

const FACTS: Record<string, string> = {
  forecast_units: "Forecast",
  actual_units: "Sold",
  under_forecast_pct: "Under forecast",
  over_forecast_pct: "Over forecast",
  last_day: "Last day with data",
};
export const factName = (name: string): string => FACTS[name] ?? capital(spaced(name));

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

/** "2013-06" is "June 2013". */
export function monthName(month: string): string {
  const [year, number] = month.split("-");
  return `${MONTHS[Number(number) - 1] ?? month} ${year}`;
}

// --- the agents and their quality ---------------------------------------------------------------------------

/** An agent's folder name in words: "sales_chat" is "Sales chat". */
export const agentName = (folder: string): string => capital(spaced(folder));

/** A share as a percent: 0.93 is "93%". Another way to write the same number, never a new one. */
export const percent = (share: number): string => `${Number((share * 100).toFixed(1))}%`;

export const SIGNALS: Record<Signal, string> = {
  approve: DECISIONS.approve.text,
  edit: DECISIONS.edit.text,
  reject: DECISIONS.reject.text,
  dismiss: DECISIONS.dismiss.text,
  outcome: DECISIONS.outcome.text,
  thumb_up: "Thumb up",
  thumb_down: "Thumb down",
  correction: "Corrected",
  check_failed: "Check failed",
  repair_used: "Repaired once",
  refused: "Refused",
  limit_hit: "Limit reached",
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
