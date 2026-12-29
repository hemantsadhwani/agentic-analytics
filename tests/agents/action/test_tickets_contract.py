"""The two tools of the tickets server, and the interface each ticket store implements."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from agentic_reporting.agents.action.tickets_contract import (
    TOOLS,
    OpenedTicket,
    OpenTicketIn,
    TicketBackend,
    TicketState,
    labels_of,
    sent_title,
)
from agentic_reporting.workflows.tower.records import DRAFT_TITLE_CHARS, ProposedAction

REQUEST: dict[str, Any] = {
    "case_id": "C-0a1b2c3d4e", "kind": "data_gap", "owner": "data-team",
    "title": "Reseller sales data stops early", "body": "The data stops on 29 November 2013.",
    "idempotency_key": "C-0a1b2c3d4e"}


class NotebookBackend:
    """A ticket store in memory: the smallest thing the interface allows."""

    name = "builtin"

    def __init__(self) -> None:
        self.tickets: dict[str, OpenedTicket] = {}

    def open(self, request: OpenTicketIn) -> OpenedTicket:
        opened = OpenedTicket(ticket_id=f"T-{len(self.tickets) + 1}", url=f"/cases/{request.case_id}",
                              backend="builtin")
        return self.tickets.setdefault(request.idempotency_key, opened)

    def status(self, ticket_id: str) -> TicketState:
        return TicketState(status="open")


def test_the_tools_and_their_fields_are_the_agreed_ones() -> None:
    fields = {name: (list(tool.input.model_fields), list(tool.output.model_fields))
              for name, tool in TOOLS.items()}
    assert fields == {
        "open_ticket": (["case_id", "kind", "owner", "title", "body", "idempotency_key"],
                        ["ticket_id", "url", "backend", "note"]),
        "ticket_status": (["ticket_id"], ["status", "outcome"])}


def test_only_open_ticket_writes() -> None:
    assert [name for name, tool in TOOLS.items() if tool.writes] == ["open_ticket"]


def test_a_backend_opens_one_ticket_for_one_key() -> None:
    backend: TicketBackend = NotebookBackend()
    request = OpenTicketIn.model_validate(REQUEST)
    assert backend.open(request) == backend.open(request)
    assert backend.status("T-1").outcome is None


@pytest.mark.parametrize("changes", [
    {"case_id": "0412"}, {"kind": "refund"}, {"owner": "Somebody Else"}, {"title": ""},
    {"title": "two\nlines"}, {"body": "One. Two. Three. Four."}, {"idempotency_key": ""}, {"cc": "all"},
])
def test_a_wrong_request_is_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        OpenTicketIn.model_validate({**REQUEST, **changes})


def test_an_open_ticket_has_no_outcome_yet() -> None:
    assert TicketState(status="closed", outcome="cause_confirmed").outcome == "cause_confirmed"
    with pytest.raises(ValidationError, match="closed"):
        TicketState(status="open", outcome="cause_confirmed")


@pytest.mark.parametrize("url", ["javascript:alert(1)", "http://example.com", "//example.com"])
def test_a_ticket_link_is_https_or_our_own_page(url: str) -> None:
    with pytest.raises(ValidationError):
        OpenedTicket(ticket_id="T-1", url=url, backend="builtin")


# --- a replay says so on the ticket -----------------------------------------------------------------

def test_the_ticket_of_a_replay_says_so_in_its_title_and_its_label() -> None:
    title = sent_title("Bikes in Germany", replay=True)
    assert title == "[Replay] Bikes in Germany"
    assert labels_of(title) == ["replay"]
    assert sent_title(title, replay=True) == title


def test_the_ticket_of_a_live_case_is_sent_as_written() -> None:
    title = sent_title("Bikes in Germany", replay=False)
    assert title == "Bikes in Germany"
    assert labels_of(title) == []


def test_the_longest_draft_still_fits_after_it_is_marked() -> None:
    longest = "B" * DRAFT_TITLE_CHARS
    ProposedAction(kind="data_gap", owner="data-team", title=longest, body="Please look.")
    title = sent_title(longest, replay=True)
    assert OpenTicketIn.model_validate({**REQUEST, "title": title}).title == title
