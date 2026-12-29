"""What the approval routes ask for: decide, dismiss, what waits, who decided, how a ticket ended.

Each function is one route's whole work (``api/routes/tower.py``). The route has checked the role and
the shape. This desk keeps the owner rule: a case ``Caller.may_see`` refuses is ``NotFound``.
"""

from __future__ import annotations

from agentic_reporting.workflows.tower.caller import Caller
from agentic_reporting.workflows.tower.records import Case, Decision, Outcome
from agentic_reporting.workflows.tower.views import Approvals, Audit


def decide(caller: Caller, case_id: str, decision: Decision) -> Case:
    """Keep the decision and start the second run (act, close). ``NotNow`` when the case does not wait."""
    raise NotImplementedError("built by stream BE2")


def dismiss(caller: Caller, case_id: str) -> Case:
    """Close the case as ``dismissed``: the approver says it is no real change."""
    raise NotImplementedError("built by stream BE2")


def approvals(caller: Caller) -> Approvals:
    """The proposed tickets that wait for a person."""
    raise NotImplementedError("built by stream BE2")


def audit(caller: Caller) -> Audit:
    """Every decision about a case, a ticket or a report."""
    raise NotImplementedError("built by stream BE2")


def close_ticket(caller: Caller, ticket_id: str, outcome: Outcome) -> Case:
    """Close a ticket of the built-in store with its outcome. ``NotNow`` for a ticket in Jira."""
    raise NotImplementedError("built by stream BE2")
