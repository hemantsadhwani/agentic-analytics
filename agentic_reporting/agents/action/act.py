"""Opening the ticket. It runs only after a person's yes, in the second run of the case."""

from __future__ import annotations

from agentic_reporting.agents.action.tickets_contract import OpenTicketIn, TicketBackend, sent_title
from agentic_reporting.workflows.tower.records import Case, Ticket


def act(case: Case, tickets: TicketBackend) -> Case:
    """The case with the ticket that was opened, closed as ``ticket_opened``. The case id is the
    idempotency key, so doing this twice opens one ticket. ``TicketsUnavailable`` when it cannot be opened
    now: the case is not changed, and its message is one plain line for the page."""
    if case.ticket is not None:
        return case
    if not case.said_yes or case.action is None:
        raise ValueError("only a person's yes opens a ticket")
    opened = tickets.open(_request(case))
    ticket = Ticket(id=opened.ticket_id, backend=opened.backend, url=opened.url, note=opened.note)
    return case.changed(status="close", closed_as="ticket_opened", ticket=ticket)


def _request(case: Case) -> OpenTicketIn:
    """The ticket as it is sent: the person's words where they edited, the draft's elsewhere."""
    title = case.decision.edited_title or case.action.title
    return OpenTicketIn(case_id=case.id, kind=case.action.kind, owner=case.action.owner,
                        title=sent_title(title, replay=case.replay),
                        body=case.decision.edited_body or case.action.body, idempotency_key=case.id)
