// After a person's yes: the tool opens the ticket, and the page links to it.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, ExternalLink } from "lucide-react";
import { Link, useLocation } from "react-router";
import { Button } from "@agentic/console-kit/button";
import { closeTicket, towerKeys, type Board, type Case, type Outcome, type Ticket } from "@/api/tower";
import { useAuth } from "@/auth/AuthProvider";
import { OUTCOMES, ownerName } from "@/words";
import { Section } from "./Section";
import { SendAgain } from "./SendAgain";
import { currentStep, saidYes, ticketStage } from "./stages";

const SYSTEM: Record<Ticket["backend"], string> = { builtin: "the built-in ticket list", jira: "Jira" };

/** The way to the ticket: Jira in a new tab, or the built-in one's own page unless this is it. */
function TicketLink({ ticket }: { ticket: Ticket }) {
  const { pathname } = useLocation();
  if (ticket.url === pathname) return null;
  if (ticket.url.startsWith("/"))
    return (
      <Button asChild className="h-11 px-5 text-base">
        <Link to={ticket.url}>Open the ticket <ArrowRight aria-hidden /></Link>
      </Button>
    );
  return (
    <Button asChild className="h-11 px-5 text-base">
      <a href={ticket.url} target="_blank" rel="noreferrer">
        Open {ticket.id} in {SYSTEM[ticket.backend]} <ExternalLink aria-hidden />
        <span className="sr-only">(new tab)</span>
      </a>
    </Button>
  );
}

/** How the ticket ended. In Jira its owner says so there; here an approver does. */
function Ending({ one, ticket }: { one: Case; ticket: Ticket }) {
  const { status, approver } = useAuth();
  const client = useQueryClient();
  const { mutate, isPending, data } = useMutation({
    mutationFn: (outcome: Outcome) => closeTicket(ticket.id, outcome),
    onSuccess: (answer) => {
      if (answer.ok) client.setQueryData(towerKeys.case(one.id), answer);
      void client.invalidateQueries({ queryKey: towerKeys.all });
      void client.invalidateQueries({ queryKey: towerKeys.quality });
    },
  });
  if (one.outcome) return <p>How it ended: <strong>{OUTCOMES[one.outcome]}</strong>.</p>;
  if (ticket.backend !== "builtin" || status !== "in" || !approver) return null;
  return (
    <div role="group" aria-label="How did the ticket end?" className="flex flex-wrap items-center gap-2 border-t pt-2.5">
      <span className="text-ink2">When the work is done, how did it end?</span>
      {(Object.entries(OUTCOMES) as [Outcome, string][]).map(([outcome, words]) => (
        <Button key={outcome} type="button" variant="outline" className="h-11" disabled={isPending} onClick={() => mutate(outcome)}>{words}</Button>
      ))}
      {data && !data.ok ? <p role="alert" className="text-bad">{data.message}</p> : null}
    </div>
  );
}

function Opened({ one, ticket }: { one: Case; ticket: Ticket }) {
  return (
    <>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3 rounded-lg bg-wash-good px-4 py-2.5">
        <p className="text-lg">
          Ticket <strong>{ticket.id}</strong> is {ticket.status} in {SYSTEM[ticket.backend]}
          {one.action ? <>, for <strong>{ownerName(one.action.owner)}</strong></> : null}.
        </p>
        <TicketLink ticket={ticket} />
        {ticket.note ? <p className="basis-full text-ink2">{ticket.note}</p> : null}
      </div>
      <Ending one={one} ticket={ticket} />
    </>
  );
}

/** The ticket step. Hidden when the case ended without one. After a yes that opened no ticket: send it again. */
export function TicketStep({ one, board }: { one: Case; board: Board | null }) {
  const stage = ticketStage(one, board);
  if (one.closed_as && !one.ticket) return null;
  return (
    <Section title="Open the ticket" who={["tool"]} {...stage} current={currentStep(one, board) === "ticket"}>
      {one.ticket ? <Opened one={one} ticket={one.ticket} /> : null}
      {!one.ticket && one.decision && saidYes(one) ? <SendAgain one={one} decision={one.decision} failed={stage.state === "failed"} /> : null}
    </Section>
  );
}
