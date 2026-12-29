"""What the approval routes ask for: decide, dismiss, what waits, who decided, how a ticket ended.

Each function is one route's whole work (``api/routes/tower.py``). The route has checked the role and
the shape. This desk keeps the owner rule: a case ``Caller.may_see`` refuses is ``NotFound``.

**One decision for each case.** The audit row is written first, create-only. Whoever writes it first has
decided, and everybody after that gets the decision that is there. Then the case is saved, the feedback
is recorded and the second run starts. A crash in between is finished when the decision is sent again.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from functools import cache

from agentic_reporting.agents.action import signals
from agentic_reporting.agents.action.rules import text_problems
from agentic_reporting.agents.action.ticket_items import TicketItems
from agentic_reporting.agents.action.tickets_contract import TicketsUnavailable
from agentic_reporting.core import audit as audit_log
from agentic_reporting.core.audit import CaseRow
from agentic_reporting.core.refusals import NotFound, NotNow
from agentic_reporting.core.store import ORG, StateStore, open_from_env
from agentic_reporting.workflows.tower import store as cases
from agentic_reporting.workflows.tower.caller import Caller
from agentic_reporting.workflows.tower.records import Case, Decision, Outcome
from agentic_reporting.workflows.tower.views import Approvals, Audit, AuditRow, WaitingAction

DECIDED = "This case is already decided."
NOT_WAITING = "This case does not wait for a person."
IN_JIRA = "This ticket is in Jira. Close it there with one of the three labels; it shows here by itself."
ENDED = "This ticket is already closed with another outcome."
RUN_AGAIN_AFTER = timedelta(minutes=2)  # a yes sent again after this long tries the second run again
REPORT_DECISIONS = {"approved": "approve", "rejected": "reject"}


@cache
def _state() -> StateStore:
    """The product's state, opened once per process."""
    return open_from_env()


def _now() -> datetime:
    return datetime.now(UTC)


# --- yes, no, edit, dismiss ---------------------------------------------------------------------------

def decide(caller: Caller, case_id: str, decision: Decision) -> Case:
    """Keep the decision and start the second run (act, close). ``NotNow`` when the case does not wait."""
    broken = text_problems(decision.edited_title or "", decision.edited_body or "")
    if broken:
        raise NotNow(" ".join(broken.values()))
    case = _case_to_decide(caller, case_id)
    return _settle(case, signals.decision_row(_state(), case, decision))


def dismiss(caller: Caller, case_id: str) -> Case:
    """Close the case as ``dismissed``: the approver says it is no real change."""
    case = _case_to_decide(caller, case_id)
    return _settle(case, signals.other_row(_state(), case, caller.owner, _now()))


def _visible_case(caller: Caller, case_id: str) -> Case:
    """The organisation's case with this id, or the caller's own."""
    for owner in dict.fromkeys((ORG, caller.owner)):
        case = cases.read(_state(), owner, case_id) if owner else None
        if case is not None and caller.may_see(case):
            return case
    raise NotFound(case_id)


def _case_to_decide(caller: Caller, case_id: str) -> Case:
    case = _visible_case(caller, case_id)
    if not caller.may_decide(case):
        raise NotFound(case_id)
    return case


def _settle(case: Case, wanted: CaseRow) -> Case:
    """Carry out the first decision about ``case``: ``wanted``, or the one somebody made before."""
    first = audit_log.find_case(_state(), case.owner, case.id)
    if first is None:
        if case.status != "wait_for_person":
            raise NotNow(NOT_WAITING)
        first = audit_log.record_case(_state(), case.owner, wanted)
    case = _carry_out(case, first)
    if not first.says_the_same(wanted):
        raise NotNow(DECIDED)
    return case


def _carry_out(case: Case, row: CaseRow) -> Case:
    """Save what ``row`` decides, record the feedback, start the second run for a yes. Safe to repeat."""
    is_new = _waits_for_a_decision(case)
    if is_new:
        case = _decided(case, row)
        cases.save(_state(), case)
    signals.give_feedback(case, row)
    if (is_new and case.said_yes) or _still_without_ticket(case):
        from agentic_reporting.workflows.tower.runs import start_act_run
        start_act_run(case.id)
    return case


def _still_without_ticket(case: Case) -> bool:
    """A yes that opened no ticket for a while: Jira was down, or the run died. It needs a person again."""
    return case.said_yes and case.status != "close" and _now() - case.decision.at > RUN_AGAIN_AFTER


def _decided(case: Case, row: CaseRow) -> Case:
    if row.decision == "dismiss":
        return case.changed(status="close", closed_as="dismissed")
    decision = signals.decision_in(row)
    if row.decision == "reject":
        return case.changed(status="close", closed_as="rejected", decision=decision)
    return case.changed(decision=decision)


# --- what waits, and who decided ------------------------------------------------------------------------

def _owners(caller: Caller) -> list[str]:
    return [owner for owner in dict.fromkeys((ORG, caller.owner)) if owner]


def approvals(caller: Caller) -> Approvals:
    """The proposed tickets that wait for a person, the oldest first. A yes whose ticket could not be
    opened is on the list again: the same yes, sent once more, tries again."""
    seen = [case for owner in _owners(caller) for case in cases.cases_of(_state(), owner)]
    waiting = [case for case in seen if _waits_for_a_decision(case) or _still_without_ticket(case)]
    return Approvals(actions=[
        WaitingAction(case_id=case.id, title=case.title, action=case.action, rules=case.rules,
                      replay=case.replay, opened_at=case.opened_at, closes_at=case.closes_at,
                      you_may_decide=caller.may_decide(case))
        for case in sorted(waiting, key=lambda case: case.opened_at)])


def _waits_for_a_decision(case: Case) -> bool:
    return case.status == "wait_for_person" and case.decision is None


def audit(caller: Caller) -> Audit:
    """Every decision about a case, a ticket or a report, the newest first."""
    rows = [_case_view(row) for owner in _owners(caller) for row in audit_log.recent_cases(_state(), owner)]
    rows += [_report_view(row) for row in audit_log.recent(_state(), limit=50)
             if row["decision"] in REPORT_DECISIONS]
    return Audit(rows=sorted(rows, key=lambda row: row.at, reverse=True))


def _case_view(row: CaseRow) -> AuditRow:
    return AuditRow(at=row.at, who=row.who, decision=row.decision, reason=row.reason, about="case",
                    id=row.case, title=row.title)


def _report_view(row: dict[str, object]) -> AuditRow:
    return AuditRow(at=row["created_at"], who=signals.shown_name(_state(), f"u:{row['decided_by']}"),
                    decision=REPORT_DECISIONS[row["decision"]], about="report", id=row["thread"],
                    title=str(row["spec"]).replace("_", " ").replace("-", " ").capitalize())


# --- how a ticket ended -----------------------------------------------------------------------------------

def close_ticket(caller: Caller, ticket_id: str, outcome: Outcome) -> Case:
    """Close a ticket of the built-in store with its outcome. ``NotNow`` for a ticket in Jira."""
    items = TicketItems(_state())
    item = items.ticket(ticket_id)
    if item is None:
        raise NotFound(ticket_id)
    case = _case_to_decide(caller, item.request.case_id)
    if case.ticket is None:
        raise NotNow("This case is still being closed. Try again in a moment.")
    if item.ticket.backend == "jira":
        raise NotNow(IN_JIRA)
    row = signals.other_row(_state(), case, caller.owner, _now(), outcome)
    first = audit_log.record_case(_state(), case.owner, row)
    items.close(ticket_id, first.reason)
    case = _ended(case, first)
    if first.reason != outcome:
        raise NotNow(ENDED)
    return case


def with_outcome(case: Case) -> Case:
    """The case as its page shows it: for an open Jira ticket, Jira is asked how it is doing, at most once
    a minute. Jira does not answer: the case as it was."""
    ticket = case.ticket
    if ticket is None or ticket.backend != "jira" or case.outcome:
        return case
    if not TicketItems(_state()).may_poll(ticket.id):
        return case
    from agentic_reporting.agents.action.tickets_client import tickets_from_env
    try:
        now = tickets_from_env(_state()).status(ticket.id)
    except (TicketsUnavailable, LookupError):
        return case
    if now.outcome:
        row = signals.other_row(_state(), case, signals.JIRA, _now(), now.outcome)
        return _ended(case, audit_log.record_case(_state(), case.owner, row))
    if now.status != ticket.status:
        case = case.changed(ticket={**ticket.model_dump(), "status": now.status})
        cases.save(_state(), case)
    return case


def _ended(case: Case, row: CaseRow) -> Case:
    """Keep how the ticket ended, and record it as feedback."""
    if case.outcome is None:
        case = case.changed(ticket={**case.ticket.model_dump(), "status": "closed"}, outcome=row.reason)
        cases.save(_state(), case)
    signals.give_feedback(case, row)
    return case
