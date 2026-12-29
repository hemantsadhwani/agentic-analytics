"""What a decision leaves behind besides the case: one audit row, and one feedback record.

The audit row says who, when, what and why, for people (``core/audit.py``). The feedback record says the
same in codes, for the improvement team (``core/feedback.py``). Both may be written twice and are kept once.
"""

from __future__ import annotations

from datetime import datetime

from agentic_reporting.core import feedback
from agentic_reporting.core.audit import CaseRow
from agentic_reporting.core.feedback_record import Feedback, Prompt, Subject
from agentic_reporting.core.names import known_first_name
from agentic_reporting.core.store import StateStore
from agentic_reporting.workflows.tower.records import Case, Decision, Outcome

JIRA = "system:jira"                    # who says how a Jira ticket ended: whoever closed it there
NO_REAL_CHANGE = "not_a_real_change"
NAMELESS = "An approver"                # until we know the person's first name


def shown_name(state: StateStore, by: str) -> str:
    """A first name for the page, never an id."""
    return "Jira" if by == JIRA else known_first_name(by, state) or NAMELESS


def decision_row(state: StateStore, case: Case, decision: Decision) -> CaseRow:
    """The audit row of a yes, a no or an edit."""
    return CaseRow(case=case.id, title=case.title, at=decision.at.isoformat(timespec="seconds"),
                   by=decision.by, who=shown_name(state, decision.by), decision=decision.decision,
                   reason=decision.reason or "", edited_title=decision.edited_title,
                   edited_body=decision.edited_body)


def other_row(state: StateStore, case: Case, by: str, at: datetime,
              outcome: Outcome | None = None) -> CaseRow:
    """The audit row of a dismissal, or of a ticket's outcome."""
    return CaseRow(case=case.id, title=case.title, at=at.isoformat(timespec="seconds"), by=by,
                   who=shown_name(state, by), decision="outcome" if outcome else "dismiss",
                   reason=outcome or NO_REAL_CHANGE)


def decision_in(row: CaseRow) -> Decision:
    """The decision that a kept row holds."""
    return Decision(decision=row.decision, reason=row.reason or None, by=row.by, at=row.at,
                    edited_title=row.edited_title, edited_body=row.edited_body)


def give_feedback(case: Case, row: CaseRow) -> None:
    """Record the row as feedback. A yes, a no and an edit are about the action agent's words, an outcome
    is about the investigation, and a dismissal is about the watcher, which is code."""
    about = {"dismiss": None, "outcome": "investigation"}.get(row.decision, "action")
    by_action = about == "action" and case.action is not None and bool(case.action.prompt_hash)
    feedback.record(Feedback(
        id=f"f-{case.id}-{row.slot}", at=row.at, signal=row.decision, reason=row.reason or None,
        subject=Subject(kind="case", id=case.id), agent=about, trace_id=case.trace_id, release=case.release,
        prompt=Prompt(name="ticket", hash=case.action.prompt_hash) if by_action else None,
        model=case.action.model or None if by_action else None, by=row.by))
