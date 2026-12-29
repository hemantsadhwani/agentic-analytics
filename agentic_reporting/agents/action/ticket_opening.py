"""One key, one ticket: which store opens it, and what a repeated call gets (ADR-0055).

    tickets = TicketOpening(items, jira=None)       # jira=None: Jira is off
    tickets.open(request)                           # the same key never opens a second ticket

The order matters. The key is held first, then the store opens the ticket, then the ticket is kept.
A call that dies in between leaves a held key. After ``BUSY_SECONDS`` the next call takes it over, and
the Jira store looks for the ticket before it opens one.

The store is chosen once per key: Jira when it is on and today's Jira tickets are not used up, else the
built-in one. When Jira's daily limit was the reason, the ticket says so (``note``). Who approved is not
checked here: the server lets only the act step's role open a ticket, and a visitor can approve nothing
(``records.Decision``). That holds for a replay as for a live case.
"""

from __future__ import annotations

from datetime import UTC, datetime

from agentic_reporting.agents.action.rules import spec
from agentic_reporting.agents.action.ticket_items import Claim, StoreChoice, TicketItem, TicketItems
from agentic_reporting.agents.action.tickets_contract import (
    NothingOpened,
    OpenedTicket,
    OpenTicketIn,
    TicketBackend,
    TicketState,
    TicketsUnavailable,
)
from agentic_reporting.workflows.tower.records import Backend

JIRA_IS_FULL = "Jira's limit of {limit} tickets a day was reached, so the built-in store was used."
JIRA_IS_OFF = "This ticket belongs in Jira, and Jira is switched off."


class BuiltinTickets:
    """The built-in store: the item that ``TicketItems`` keeps is the ticket. Its page is the case."""

    def __init__(self, items: TicketItems) -> None:
        self.items = items

    def open(self, request: OpenTicketIn) -> OpenedTicket:
        """The ticket of a case always has the same id, so a repeat makes no second one."""
        return OpenedTicket(ticket_id=f"T-{request.case_id.removeprefix('C-')}",
                            url=f"/cases/{request.case_id}", backend="builtin")

    def status(self, ticket_id: str) -> TicketState:
        """Where the ticket is; ``LookupError`` when there is no such ticket."""
        item = self.items.ticket(ticket_id)
        if item is None:
            raise LookupError(ticket_id)
        return item.state


class TicketOpening:
    """Both stores behind the one interface that the MCP server offers."""

    def __init__(self, items: TicketItems, jira: TicketBackend | None = None) -> None:
        self.items, self.jira, self.builtin = items, jira, BuiltinTickets(items)

    def open(self, request: OpenTicketIn) -> OpenedTicket:
        """Open the ticket in the store of its key, or return the one that is open already."""
        key = request.idempotency_key
        claim = self.items.take(key, self._choose)
        if claim.ticket:
            return claim.ticket
        opened = self._open_held(key, claim, request).model_copy(update={"note": claim.note})
        now = datetime.fromtimestamp(self.items.clock(), UTC).isoformat(timespec="seconds")
        self.items.finish(key, claim, TicketItem(request=request, ticket=opened, opened_at=now))
        return opened

    def status(self, ticket_id: str) -> TicketState:
        """Where the ticket is; ``LookupError`` when there is no such ticket."""
        item = self.items.ticket(ticket_id)
        if item is None:
            raise LookupError(ticket_id)
        return self._store(item.ticket.backend).status(ticket_id)

    def _open_held(self, key: str, claim: Claim, request: OpenTicketIn) -> OpenedTicket:
        try:
            return self._store(claim.backend).open(request)
        except NothingOpened:
            self.items.let_go(key, claim)
            raise

    def _choose(self) -> StoreChoice:
        if self.jira is not None and self.items.count_jira():
            return StoreChoice("jira")
        self.items.count_builtin()
        return StoreChoice("builtin", JIRA_IS_FULL.format(limit=spec().a_day.jira) if self.jira else "")

    def _store(self, backend: Backend) -> TicketBackend:
        if backend == "builtin":
            return self.builtin
        if self.jira is None:
            raise TicketsUnavailable(JIRA_IS_OFF)
        return self.jira
