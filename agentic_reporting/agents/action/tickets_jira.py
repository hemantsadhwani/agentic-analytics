"""The Jira store: one issue per case, found again by its label.

* **Opening.** It first looks for an issue with the label ``case-<case id>``: a call that died after Jira
  took the order left one there. Only when there is none does it open one. Jira needs some seconds before
  a new issue can be found; a dead call's key stays held for longer than that (``BUSY_SECONDS``).
* **Status.** Jira's status category "done" is closed. How it ended is a label that the person who closes
  the issue sets: ``cause-confirmed``, ``not-the-cause`` or ``no-action-needed``. No label, or two of
  them: no outcome.
"""

from __future__ import annotations

from typing import Any, get_args

from agentic_reporting.agents.action.jira_client import JiraClient
from agentic_reporting.agents.action.tickets_contract import (
    OpenedTicket,
    OpenTicketIn,
    TicketState,
    labels_of,
)
from agentic_reporting.workflows.tower.records import Outcome

ISSUE = "/rest/api/3/issue"
SEARCH = "/rest/api/3/search/jql"
ISSUE_TYPE = "Task"
OUTCOME_LABELS: dict[str, Outcome] = {name.replace("_", "-"): name for name in get_args(Outcome)}


def case_label(case_id: str) -> str:
    """The label that leads from a case to its issue."""
    return f"case-{case_id}"


class JiraTickets:
    """Tickets as Jira issues. ``product`` is the address of our own page, for the link back."""

    def __init__(self, jira: JiraClient, product: str) -> None:
        self.jira, self.product = jira, product.rstrip("/")

    def open(self, request: OpenTicketIn) -> OpenedTicket:
        """The issue of this case: the one that is there, else a new one."""
        key = self._find(request.case_id) or self._create(request)
        return OpenedTicket(ticket_id=key, url=f"{self.jira.account.site}/browse/{key}", backend="jira")

    def status(self, ticket_id: str) -> TicketState:
        """Where the issue is, and how it ended when the person who closed it said so."""
        fields = self.jira.get(f"{ISSUE}/{ticket_id}", fields="status,labels")["fields"]
        if fields["status"]["statusCategory"]["key"] != "done":
            return TicketState(status="open")
        said = [OUTCOME_LABELS[label] for label in fields["labels"] if label in OUTCOME_LABELS]
        return TicketState(status="closed", outcome=said[0] if len(said) == 1 else None)

    def _find(self, case_id: str) -> str | None:
        project, label = self.jira.account.project, case_label(case_id)
        query = f'project = "{project}" AND labels = "{label}" ORDER BY created'
        issues = self.jira.get(SEARCH, jql=query, fields="labels", maxResults="1").get("issues", [])
        return issues[0]["key"] if issues else None

    def _create(self, request: OpenTicketIn) -> str:
        fields = {"project": {"key": self.jira.account.project}, "issuetype": {"name": ISSUE_TYPE},
                  "summary": request.title, "description": self._description(request),
                  "labels": [case_label(request.case_id), *labels_of(request.title)]}
        return self.jira.post(ISSUE, {"fields": fields})["key"]

    def _description(self, request: OpenTicketIn) -> dict[str, Any]:
        """The text in Atlassian Document Format: Jira's v3 API takes a tree, not a string."""
        link = {"type": "link", "attrs": {"href": f"{self.product}/cases/{request.case_id}"}}
        how = "When you close this, add one label: " + ", ".join(OUTCOME_LABELS) + "."
        return {"type": "doc", "version": 1, "content": [
            _paragraph(_text(request.body)),
            _paragraph(_text(f"For: {request.owner}. Kind: {request.kind.replace('_', ' ')}.")),
            _paragraph(_text(f"Open the case {request.case_id}", link)),
            _paragraph(_text(how))]}


def _paragraph(*parts: dict[str, Any]) -> dict[str, Any]:
    return {"type": "paragraph", "content": list(parts)}


def _text(words: str, *marks: dict[str, Any]) -> dict[str, Any]:
    return {"type": "text", "text": words, **({"marks": list(marks)} if marks else {})}
