"""What the state table keeps about tickets. Every item belongs to the organisation.

* ``ticket_claim``, one per idempotency key: who is opening this ticket now, in which store, and the
  ticket once it is open. It is written BEFORE the ticket system is called, so a crash leaves a trace.
* ``ticket``, one per ticket id: the way from a ticket back to its case; for the built-in store it is
  the ticket itself.
* ``ticket_count``, one per day: how many were opened, for the daily caps.
* ``ticket_poll``, one per Jira ticket, gone after a minute: its status was read just now.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict

from agentic_reporting.agents.action.rules import Today, spec
from agentic_reporting.agents.action.tickets_contract import (
    NothingOpened,
    OpenedTicket,
    OpenTicketIn,
    TicketState,
)
from agentic_reporting.core.store.base import ORG, AddOptions, PutOptions, StateStore
from agentic_reporting.workflows.tower.records import Backend, Outcome

CLAIM_KIND = "ticket_claim"
TICKET_KIND = "ticket"
COUNT_KIND = "ticket_count"
POLL_KIND = "ticket_poll"
BUSY_SECONDS = 90                       # longer than the tickets function may live (60 s, tickets.tf)
POLL_SECONDS = 60
KEEP_COUNT_SECONDS = 3 * 86400
BUSY = "This ticket is being opened just now. Try again in two minutes."


@dataclass(frozen=True)
class StoreChoice:
    """The store for a ticket, and one plain sentence when it is not the one a person would expect."""
    backend: Backend
    note: str = ""


class _Item(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Claim(_Item):
    """One idempotency key: its store and why, the attempt that holds it, and the ticket once it is open."""
    backend: Backend
    note: str = ""
    attempt: int
    busy_until: float
    ticket: OpenedTicket | None = None


class TicketItem(_Item):
    """One ticket: what was asked, where it is, and for the built-in store how it ended."""
    request: OpenTicketIn
    ticket: OpenedTicket
    opened_at: str
    state: TicketState = TicketState(status="open")


class TicketItems:
    """The ticket items in the state table."""

    def __init__(self, state: StateStore, clock: Callable[[], float] = time.time) -> None:
        self.state, self.clock = state, clock

    # --- opening: one key, one ticket ---

    def take(self, key: str, choose: Callable[[], StoreChoice]) -> Claim:
        """Hold ``key`` for this call, or return its claim with the ticket that is open already.
        ``NothingOpened`` while another call holds it. ``choose`` names the store, once per key."""
        held = self.claim_of(key)
        if held and (held.ticket or held.busy_until > self.clock()):
            if held.ticket:
                return held
            raise NothingOpened(BUSY)
        store = StoreChoice(held.backend, held.note) if held else choose()
        claim = Claim(backend=store.backend, note=store.note, attempt=held.attempt + 1 if held else 1,
                      busy_until=self.clock() + BUSY_SECONDS)
        # Two calls may get here together. ``rising`` lets one write of the same attempt through.
        body = claim.model_dump(mode="json")
        if not self.state.put(ORG, CLAIM_KIND, key, body, PutOptions(rising="attempt")):
            raise NothingOpened(BUSY)
        return claim

    def let_go(self, key: str, claim: Claim) -> None:
        """Free a key whose ticket was certainly not opened, so the next call may try at once."""
        self._write(key, claim.model_copy(update={"busy_until": 0.0}))

    def finish(self, key: str, claim: Claim, item: TicketItem) -> None:
        """Keep the ticket that was opened. The ticket first: a crash in between is finished next time."""
        self.state.put(ORG, TICKET_KIND, item.ticket.ticket_id, item.model_dump(mode="json"),
                       PutOptions(create_only=True))
        self._write(key, claim.model_copy(update={"ticket": item.ticket}))

    def claim_of(self, key: str) -> Claim | None:
        """What is known about this key."""
        body = self.state.get(ORG, CLAIM_KIND, key)
        return Claim.model_validate(body) if body else None

    def _write(self, key: str, claim: Claim) -> None:
        self.state.put(ORG, CLAIM_KIND, key, claim.model_dump(mode="json"))

    # --- the tickets ---

    def ticket(self, ticket_id: str) -> TicketItem | None:
        """One ticket, or None."""
        body = self.state.get(ORG, TICKET_KIND, ticket_id)
        return TicketItem.model_validate(body) if body else None

    def close(self, ticket_id: str, outcome: Outcome) -> None:
        """Close a ticket of the built-in store."""
        item = self.ticket(ticket_id)
        if item is None:
            raise LookupError(ticket_id)
        closed = item.model_copy(update={"state": TicketState(status="closed", outcome=outcome)})
        self.state.put(ORG, TICKET_KIND, ticket_id, closed.model_dump(mode="json"))

    # --- counting and polling ---

    def today(self) -> Today:
        """What was opened today; ``rules.check_rules`` counts the daily cap from it."""
        counts = self.state.get(ORG, COUNT_KIND, self._day()) or {}
        return Today(tickets=int(counts.get("tickets", 0)))

    def count_jira(self) -> bool:
        """Count one Jira ticket; False when today's are used up, and then nothing is counted."""
        return self._count({"tickets": 1, "jira": 1}, {"jira": spec().a_day.jira})

    def count_builtin(self) -> None:
        """Count one ticket of the built-in store."""
        self._count({"tickets": 1}, None)

    def _count(self, amounts: dict[str, float], limits: dict[str, float] | None) -> bool:
        options = AddOptions(limits=limits, expires_at=int(self.clock()) + KEEP_COUNT_SECONDS)
        return self.state.add(ORG, COUNT_KIND, self._day(), amounts, options) is not None

    def _day(self) -> str:
        return datetime.fromtimestamp(self.clock(), UTC).date().isoformat()

    def may_poll(self, ticket_id: str) -> bool:
        """True at most once a minute for each ticket, whoever asks."""
        return self.state.put(ORG, POLL_KIND, ticket_id, {}, PutOptions(
            create_only=True, expires_at=int(self.clock()) + POLL_SECONDS))
