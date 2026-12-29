"""Opening the ticket. It runs only after a person's yes, in the second run of the case."""

from __future__ import annotations

from agentic_reporting.agents.action.tickets_contract import TicketBackend
from agentic_reporting.workflows.tower.records import Case


def act(case: Case, tickets: TicketBackend) -> Case:
    """The case with the ticket that was opened. The case id is the idempotency key, so doing this twice
    opens one ticket."""
    raise NotImplementedError("built by stream BE2")
