"""The two tools of the tickets MCP server, and what a ticket store must do (ADR-0055).

    open_ticket(case_id, kind, owner, title, body, idempotency_key) -> {ticket_id, url, backend, note}
    ticket_status(ticket_id)                                        -> {status, outcome}

Shapes only. The server lists each tool with the JSON schema of these models, as
``forecasting/mcp_server.py`` does, and passes the call to one ``TicketBackend``: the built-in store
or Jira. Neither the server nor a store checks the approval. The server refuses ``open_ticket`` to every
role but the act step's, and a case reaches that step only after an approver's yes.

A ticket from a replay says so. The act step marks the title (``sent_title``); the store reads the
label from that mark (``labels_of``), so the tool needs no seventh field.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agentic_reporting.workflows.tower.records import (
    Backend,
    CaseId,
    Outcome,
    TicketBody,
    TicketId,
    TicketKind,
    TicketNote,
    TicketOwner,
    TicketStatus,
    TicketTitle,
    TicketUrl,
)

IdempotencyKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
REPLAY_MARK = "[Replay] "
REPLAY_LABEL = "replay"


def sent_title(title: str, *, replay: bool) -> str:
    """The ticket's title as it is sent: a replay is marked, once, at the start."""
    return REPLAY_MARK + title if replay and not title.startswith(REPLAY_MARK) else title


def labels_of(title: str) -> list[str]:
    """The labels for a ticket with this title: ``replay`` when it carries the mark."""
    return [REPLAY_LABEL] if title.startswith(REPLAY_MARK) else []


class _Shape(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class OpenTicketIn(_Shape):
    """The ticket to open. The same ``idempotency_key`` (the case id) never opens a second one."""
    case_id: CaseId
    kind: TicketKind
    owner: TicketOwner
    title: TicketTitle
    body: TicketBody
    idempotency_key: IdempotencyKey


class OpenedTicket(_Shape):
    """The ticket that is open now: a new one, or the one this key opened before. ``note`` says why it is
    not in Jira when Jira's daily limit was reached."""
    ticket_id: TicketId
    url: TicketUrl
    backend: Backend
    note: TicketNote = ""


class TicketStatusIn(_Shape):
    """The ticket to look up."""
    ticket_id: TicketId


class TicketState(_Shape):
    """Where a ticket is. ``outcome`` is what its owner said when closing it, if they said it."""
    status: TicketStatus
    outcome: Outcome | None = None

    @model_validator(mode="after")
    def _outcome_comes_last(self) -> TicketState:
        if self.outcome is not None and self.status != "closed":
            raise ValueError("only a closed ticket has an outcome")
        return self


@dataclass(frozen=True)
class ToolShape:
    """One tool as the server lists it. ``writes``: it changes something, so few may call it."""
    description: str
    input: type[BaseModel]
    output: type[BaseModel]
    writes: bool


TOOLS: dict[str, ToolShape] = {
    "open_ticket": ToolShape("Open one ticket for an approved case. A repeated call with the same key "
                             "returns the first ticket.", OpenTicketIn, OpenedTicket, writes=True),
    "ticket_status": ToolShape("Read whether a ticket is open or closed, and its outcome.",
                               TicketStatusIn, TicketState, writes=False)}


class TicketBackend(Protocol):
    """Where tickets are opened: a store (built-in or Jira), or the MCP server in front of both."""

    def open(self, request: OpenTicketIn) -> OpenedTicket:
        """Open the ticket, or return the one this idempotency key opened before.
        ``TicketsUnavailable`` when it cannot be done now."""

    def status(self, ticket_id: str) -> TicketState:
        """Where the ticket is; ``LookupError`` when there is no such ticket."""


class TicketsUnavailable(RuntimeError):
    """The ticket system did not do it. The message is one plain line for a person; it names no secret."""


class NothingOpened(TicketsUnavailable):
    """The same, and it is certain that no ticket was opened: trying again at once is safe."""
