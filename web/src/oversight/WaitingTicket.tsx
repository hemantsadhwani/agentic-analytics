import { Link } from "react-router";
import { ArrowRight, Check, X } from "lucide-react";
import { Button } from "@agentic/console-kit/button";
import { StatusPill } from "@agentic/console-kit/status-pill";
import type { RuleResult, WaitingAction } from "@/api/tower";
import { utcDate, utcDateTime } from "@/components/time";
import { ownerName, RULE, TICKET_KIND } from "./words";

function Rule({ result }: { result: RuleResult }) {
  const Icon = result.passed ? Check : X;
  return (
    <li className="inline-flex items-center gap-1">
      <Icon aria-hidden className={result.passed ? "size-3.5 text-good" : "size-3.5 text-bad"} />
      {RULE[result.rule]}
      {result.passed ? <span className="sr-only">: passed</span> : `: ${result.reason}`}
    </li>
  );
}

/** One proposed ticket that waits: what it says, who gets it, the rules it passed, and until when. */
export function WaitingTicket({ waiting }: { waiting: WaitingAction }) {
  const { action, case_id } = waiting;
  return (
    <li className="space-y-3 rounded-xl border bg-card p-4">
      <div className="flex flex-wrap items-center gap-2">
        <StatusPill tone="warn">Waits for a person</StatusPill>
        {waiting.replay ? <StatusPill tone="neutral">Replay</StatusPill> : null}
        <span className="text-sm text-muted-foreground">
          {TICKET_KIND[action.kind]} · ticket for {ownerName(action.owner)}
        </span>
      </div>
      <div className="space-y-1">
        <h3 className="font-semibold text-balance">{action.title}</h3>
        <p className="max-w-3xl text-sm text-ink2">{action.body}</p>
      </div>
      <div className="text-sm">
        <p className="text-muted-foreground">Rules that code checked first</p>
        <ul className="mt-1 flex flex-wrap gap-x-4 gap-y-1">
          {waiting.rules.map((result) => <Rule key={result.rule} result={result} />)}
        </ul>
      </div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <Button asChild variant={waiting.you_may_decide ? "default" : "outline"} className="min-h-11">
          <Link to={`/cases/${encodeURIComponent(case_id)}`}>
            {waiting.you_may_decide ? "Decide on this case" : "Read this case"}
            <span className="sr-only">: {action.title}</span>
            <ArrowRight aria-hidden />
          </Link>
        </Button>
        <p className="text-sm text-muted-foreground">
          {waiting.you_may_decide ? "" : "Only an approver can decide. "}
          Opened {utcDateTime(waiting.opened_at)}. Closes undecided on {utcDate(waiting.closes_at)}.
        </p>
      </div>
    </li>
  );
}
