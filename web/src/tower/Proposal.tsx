// The proposed ticket: an agent drafts it, code checks the rules, a person decides.
import type { ReactNode } from "react";
import { Check, CircleX } from "lucide-react";
import type { NodeState } from "@agentic/console-kit/run-node";
import { StatusPill } from "@agentic/console-kit/status-pill";
import { cn } from "@agentic/console-kit/cn";
import type { Board, Case, Decision, ProposedAction, RuleResult } from "@/api/tower";
import { Decide } from "./Decide";
import { Section } from "./Section";
import { stageOf } from "./stages";
import { Who, type Doer } from "./Who";
import { REASONS, ownerName, ruleName, statusOf, timeOf, whyClosed } from "./words";

/** The ticket's words: the draft, or what the approver made of it. */
export const finalWords = (action: ProposedAction, decision: Case["decision"]) => ({
  title: decision?.edited_title ?? action.title,
  body: decision?.edited_body ?? action.body,
});

function Draft({ action, decision }: { action: ProposedAction; decision: Case["decision"] }) {
  const { title, body } = finalWords(action, decision);
  return (
    <div role="group" aria-label="The ticket" className="rounded-lg border-2 bg-background p-4">
      <p className="text-sm text-ink2">
        Ticket for <strong className="text-foreground">{ownerName(action.owner)}</strong>
      </p>
      <p className="mt-2 text-lg font-semibold">{title}</p>
      <p className="mt-1">{body}</p>
    </div>
  );
}

function Rule({ rule }: { rule: RuleResult }) {
  const Icon = rule.passed ? Check : CircleX;
  return (
    <li className={cn("flex items-start gap-2", !rule.passed && "font-semibold")}>
      <Icon aria-hidden className={cn("mt-0.5 size-5 shrink-0", rule.passed ? "text-good" : "text-bad")} />
      <span>
        <span className="sr-only">{rule.passed ? "Passed: " : "Not passed: "}</span>
        {ruleName(rule.rule)}
        {rule.reason ? <span className="block text-bad">{rule.reason}</span> : null}
      </span>
    </li>
  );
}

/** One of the three things that happen to a ticket before it is sent, with who does it. */
function Part({ title, who, children }: { title: string; who: Doer; children: ReactNode }) {
  return (
    <div className="space-y-2">
      <h4 className="flex flex-wrap items-center gap-2 font-semibold">
        {title}
        <Who who={who} />
      </h4>
      {children}
    </div>
  );
}

const DECIDED: Record<Decision["decision"], string> = {
  approve: "Approved as written",
  edit: "Approved with changes",
  reject: "Rejected",
};

function Decided({ decision }: { decision: Decision }) {
  return (
    <p>
      <strong>{DECIDED[decision.decision]}</strong>, {timeOf(decision.at)}.{decision.reason ? ` Reason: ${REASONS[decision.reason].toLowerCase()}.` : ""}
    </p>
  );
}

/** How far the three parts are, taken together. */
function wholeState(one: Case, board: Board | null): NodeState {
  if (one.closed_as === "refused_by_rules") return "stopped";
  const states = (["propose", "rules", "wait_for_person"] as const).map((step) => stageOf(one, board, step).state);
  return states.find((state) => state === "active" || state === "failed") ?? (states.includes("done") ? "done" : "idle");
}

/** Two states that "working" and "stopped" would not say well. */
function pillOf(one: Case): ReactNode {
  if (one.status === "wait_for_person") return <StatusPill tone="warn" className="text-[13px]">Waits for a person</StatusPill>;
  if (one.closed_as === "refused_by_rules") return <StatusPill tone="bad" className="text-[13px]">Refused by the rules</StatusPill>;
  return undefined;
}

function NoTicket({ one, why }: { one: Case; why: string }) {
  const { text, tone } = statusOf(one);
  return <Section title="No ticket" who={[]} state="unused" pill={<StatusPill tone={tone} className="text-[13px]">{text}</StatusPill>}><p>{why}</p></Section>;
}

/** The proposed ticket and what may happen to it. A case that closed without a draft says why. */
export function Proposal({ one, board }: { one: Case; board: Board | null }) {
  if (one.closed_as && !one.action) return <NoTicket one={one} why={whyClosed(one.closed_as)} />;
  return (
    <Section id="decision" title="Propose one ticket" who={one.action ? [] : ["agent", "code", "person"]} state={wholeState(one, board)} pill={pillOf(one)} className="scroll-mt-20">
      {one.action ? (
        <>
          <Part title="1. The draft" who="agent">
            <Draft action={one.action} decision={one.decision ?? null} />
          </Part>
          {one.rules?.length ? (
            <Part title="2. The rules" who="code">
              <ul aria-label="The rules" className="grid gap-x-6 gap-y-2 sm:grid-cols-2 lg:grid-cols-3">
                {one.rules.map((rule) => <Rule key={rule.rule} rule={rule} />)}
              </ul>
            </Part>
          ) : null}
          {one.status === "wait_for_person" || one.decision ? (
            <Part title="3. The decision" who="person">{one.decision ? <Decided decision={one.decision} /> : <Decide one={one} action={one.action} />}</Part>
          ) : null}
        </>
      ) : null}
    </Section>
  );
}
