// Every word the tower's screens use for a code the service sends: steps, endings, verdicts, owners,
// rules and reasons. One home, so a list, a board and a ticket name the same thing the same way.
import type { Tone } from "@agentic/console-kit/status-pill";
import type { Board, Case, CaseDecision, CaseSummary, Outcome, Review, RuleResult, Step } from "@/api/tower";

type Named = { text: string; tone: Tone };
type Ending = NonNullable<Case["closed_as"]>;
export type Reason = NonNullable<CaseDecision["reason"]>;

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
  dismissed: { text: "Not a real change", tone: "neutral", why: "An approver closed the case: it is no real change." },
  not_decided: { text: "Not decided", tone: "neutral", why: "Nobody decided in time, or a newer replay took its place. Silence is never a yes." },
  failed: { text: "Failed", tone: "bad", why: "A step failed, so the case closed without a ticket." },
};

/** Where a case is, in two or three words with their tone. */
export function statusOf(one: Pick<Case | CaseSummary, "status" | "closed_as">): Named {
  return one.closed_as ? ENDINGS[one.closed_as] : STEPS[one.status];
}

/** Why a closed case ended the way it did, in one or two sentences. */
export const whyClosed = (ending: Ending): string => ENDINGS[ending].why;

/** The demand agent's verdict: its words as on its own page, and what they mean here. */
export const VERDICTS: Record<Review["verdict"], { text: string; meaning: string }> = {
  keep: { text: "Keep the forecast", meaning: "One month like this is no reason to change it." },
  watch: { text: "Watch this series", meaning: "The forecast stays, and its next months get a closer look." },
  re_evaluate: { text: "Raise it at the next model review", meaning: "The forecast itself may be wrong. That team's own planner signs before anything changes there." },
};

const RULES: Record<RuleResult["rule"], string> = {
  allowed_kind: "This kind of ticket is allowed",
  allowed_owner: "The team is on the list",
  one_ticket_per_case: "Only one ticket for this case",
  daily_cap: "Under today's ticket limit",
  no_personal_data: "No personal data",
  safe_text: "The text is safe to send",
};
export const ruleName = (rule: RuleResult["rule"]): string => RULES[rule];

export const REASONS: Record<Reason, string> = {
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

const spaced = (code: string) => code.replaceAll(/[-_]/g, " ");
const capital = (words: string) => words.charAt(0).toUpperCase() + words.slice(1);

/** Who a ticket is for: "sales-manager/united-kingdom" is "Sales manager, United Kingdom". */
export function ownerName(owner: string): string {
  const [team = "", place] = owner.split("/");
  const name = capital(spaced(team));
  if (place === "all-regions") return `${name}, all regions`;
  return place ? `${name}, ${spaced(place).split(" ").map(capital).join(" ")}` : name;
}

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

const list = (names: string[]) => (names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names.at(-1)}`);

/** Who is at work now, and on what: one sentence, so no screen shows only a spinner. */
export function nowSentence(one: Pick<Case, "status" | "closed_as">, board: Board | null): string {
  if (one.closed_as) return whyClosed(one.closed_as);
  const broken = board?.rows.find((row) => row.step === one.status && row.state === "failed" && !row.specialist);
  if (broken?.found) return broken.found;
  if (one.status === "investigate") return investigating(board);
  return NOW[one.status];
}

const NOW: Record<Exclude<Step, "investigate">, string> = {
  open: "Code opened this case. The agents start next.",
  review: "The forecast team's agent is checking its forecast.",
  propose: "The action agent is writing the ticket.",
  rules: "Code is checking the ticket against the rules.",
  wait_for_person: "The agents have finished. A person decides what happens next.",
  act: "The person said yes. The ticket tool is opening the ticket.",
  close: "This case is closed.",
};

function investigating(board: Board | null): string {
  const lanes = board?.rows.filter((row) => row.step === "investigate" && row.specialist) ?? [];
  const working = lanes.filter((row) => row.state === "running").map((row) => row.label);
  if (working.length > 1) return `${working.length} agents are working at the same time: ${list(working)}.`;
  if (working.length === 1) return `One agent is still working: ${working[0]}.`;
  const allReported = lanes.length > 0 && lanes.every((row) => row.state === "done" || row.state === "failed");
  return allReported ? "The agents have reported. Code checks every number before the finding is shown." : "The agents are starting.";
}

const CLOCK = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "UTC" });
/** "29 Dec, 09:24 UTC". */
export const timeOf = (iso: string): string => `${CLOCK.format(new Date(iso))} UTC`;
