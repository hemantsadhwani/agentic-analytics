// The proposed ticket: an agent drafts it, code checks the rules, a person decides.
import { useState, type ReactNode } from "react";
import { Check, CircleX, Info } from "lucide-react";
import type { NodeState } from "@agentic/console-kit/run-node";
import { StatusPill } from "@agentic/console-kit/status-pill";
import { cn } from "@agentic/console-kit/cn";
import { utcTime } from "@/components/time";
import type { Board, Case, Decision, ProposedAction, RuleResult } from "@/api/tower";
import { DECISIONS, REASONS, RULES, ownerName, statusOf } from "@/words";
import { Decide, type OpenForm } from "./Decide";
import { nowSentence } from "./now";
import { Section } from "./Section";
import { currentStep, stageOf } from "./stages";
import { Who, type Doer } from "./Who";

/** The ticket's words: the draft, or what the approver made of it. */
const finalWords = (action: ProposedAction, decision: Case["decision"]) => ({
  title: decision?.edited_title ?? action.title,
  body: decision?.edited_body ?? action.body,
});

function Draft({ action, decision }: { action: ProposedAction; decision: Case["decision"] }) {
  const { title, body } = finalWords(action, decision);
  return (
    <div role="group" aria-label="The ticket" className="rounded-lg border-2 bg-background px-4 py-3">
      <p className="text-sm text-ink2">
        Ticket for <strong className="text-foreground">{ownerName(action.owner)}</strong>
      </p>
      <p className="mt-1 text-lg leading-snug font-semibold">{title}</p>
      <p className="mt-1">{body}</p>
    </div>
  );
}

/** Said when code wrote the ticket's text, because the model's draft did not pass its check. */
const DraftNote = ({ why }: { why: string }) => (
  <p className="flex items-start gap-2 text-sm text-ink2">
    <Info aria-hidden className="mt-0.5 size-4 shrink-0" />
    {why}
  </p>
);

function Rule({ rule }: { rule: RuleResult }) {
  const Icon = rule.passed ? Check : CircleX;
  return (
    <li className={cn("flex items-start gap-2", !rule.passed && "font-semibold")}>
      <Icon aria-hidden className={cn("mt-0.5 size-5 shrink-0", rule.passed ? "text-good" : "text-bad")} />
      <span>
        <span className="sr-only">{rule.passed ? "Passed: " : "Not passed: "}</span>
        {RULES[rule.rule]}
        {rule.reason ? <span className="block text-bad">{rule.reason}</span> : null}
      </span>
    </li>
  );
}

/** One of the three things that happen to a ticket before it is sent, with who does it. */
function Part({ title, who, children }: { title: string; who: Doer; children: ReactNode }) {
  return (
    <div className="space-y-1.5">
      <h4 className="flex flex-wrap items-center gap-2 font-semibold">
        {title}
        <Who who={who} />
      </h4>
      {children}
    </div>
  );
}

function Decided({ decision }: { decision: Decision }) {
  return (
    <p>
      <strong>{DECISIONS[decision.decision].text}</strong>, {utcTime(decision.at)}.{decision.reason ? ` Reason: ${REASONS[decision.reason].toLowerCase()}.` : ""}
    </p>
  );
}

/** The draft beside its rules, then the decision. While a person edits, the form stands in for both. */
function Parts({ one, action }: { one: Case; action: ProposedAction }) {
  const [form, setForm] = useState<OpenForm>(null);
  return (
    <>
      {form === "edit" ? null : (
        <div className="grid gap-x-6 gap-y-2.5 lg:grid-cols-[1.7fr_1fr]">
          <Part title="1. The draft" who={action.draft_refused ? "code" : "agent"}>
            <Draft action={action} decision={one.decision ?? null} />
            {action.draft_refused ? <DraftNote why={action.draft_refused} /> : null}
          </Part>
          {one.rules?.length ? (
            <Part title="2. The rules" who="code">
              <ul aria-label="The rules" className="space-y-0.5 text-[15px]">
                {one.rules.map((rule) => <Rule key={rule.rule} rule={rule} />)}
              </ul>
            </Part>
          ) : null}
        </div>
      )}
      {one.status === "wait_for_person" || one.decision ? (
        <Part title="3. The decision" who="person">
          {one.decision ? <Decided decision={one.decision} /> : <Decide one={one} action={action} form={form} onForm={setForm} />}
        </Part>
      ) : null}
    </>
  );
}

/** How far the three parts are, taken together. */
function wholeState(one: Case, board: Board | null): NodeState {
  const states = (["propose", "rules", "wait_for_person"] as const).map((step) => stageOf(one, board, step).state);
  return states.find((state) => state === "active" || state === "failed") ?? (states.includes("done") ? "done" : "idle");
}

/** The case's own status, where "working" and "done" would not say it well: it waits, or it ended without a ticket. */
function pillOf(one: Case): ReactNode {
  const waits = one.status === "wait_for_person" && !one.decision;
  if (!waits && (!one.closed_as || one.ticket)) return undefined;
  const { text, tone } = statusOf(one);
  return <StatusPill tone={tone} className="text-[13px]">{text}</StatusPill>;
}

/** The proposed ticket and what may happen to it. A case that closed without a draft says why. */
export function Proposal({ one, board }: { one: Case; board: Board | null }) {
  const current = currentStep(one, board) === "decide";
  if (one.closed_as && !one.action) return <Section title="No ticket" who={[]} state="unused" current={current} result={nowSentence(one, board)} pill={pillOf(one)} />;
  return (
    <Section id="decision" title="Propose one ticket" who={["agent", "code", "person"]} state={wholeState(one, board)} pill={pillOf(one)} current={current} result={one.decision ? DECISIONS[one.decision.decision].text : ""}>
      {one.action ? <Parts one={one} action={one.action} /> : null}
    </Section>
  );
}
