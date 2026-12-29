"""What the tower's routes ask for: replays, the control room, cases and their live board.

Each function is one route's whole work (``api/routes/tower.py``). The route has checked the role and
the shape. This desk keeps the owner rule (``Caller.may_see``): a case of somebody else is ``NotFound``.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from functools import cache

from agentic_reporting.agents.action import desk as action_desk
from agentic_reporting.core import demand_review, jsonlines
from agentic_reporting.core.refusals import NotFound
from agentic_reporting.core.store import ORG, StateStore, open_from_env
from agentic_reporting.workflows.tower import store
from agentic_reporting.workflows.tower.board import (
    Rows,
    agents_at_work,
    board_of,
    cost_of,
    rows_by_case,
    rows_of,
)
from agentic_reporting.workflows.tower.caller import Caller
from agentic_reporting.workflows.tower.records import Case, Step
from agentic_reporting.workflows.tower.replays import replays_from_env
from agentic_reporting.workflows.tower.views import Board, CaseList, ReplayStarted, Summary, summary_of


@cache
def _state() -> StateStore:
    """The product's state, opened once per process."""
    return open_from_env()


def start_replay(caller: Caller, month: str | None) -> ReplayStarted:
    """Start one replay run that belongs to ``caller``. No month: the one after the month they replayed
    last. ``NotNow`` for a month with nothing to open, ``LimitReached`` when a cap is used up."""
    return replays_from_env().start(caller.owner, month)


def warm_up(caller: Caller) -> ReplayStarted:
    """Wake the graph database and the demand agent, and start one replay run for this approver. The run
    itself wakes the tower's own function. It uses up no turn: the next press replays the same month."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        waking = [pool.submit(_wake_graph), pool.submit(_wake_demand_agent)]
        started = replays_from_env().start(caller.owner, None, keeps_turn=True)
        for call in waking:
            call.result()
    return started


def _wake_graph() -> None:
    """One small read: a stopped graph session starts again when it is asked something."""
    graph_id = os.environ.get("NEPTUNE_GRAPH_ID")
    if not graph_id:
        return
    from agentic_reporting.data.graphdb import GraphError, NeptuneBackend
    try:
        NeptuneBackend(graph_id).read("MATCH (n) RETURN n.name AS name LIMIT 1")
    except GraphError as error:         # it may still be starting: the replay does not need it yet
        jsonlines.emit({"event": "tower_wake", "what": "graph", "error": type(error).__name__})


def _wake_demand_agent() -> None:
    """Reading its public card starts its front door; ``available`` logs a card that failed."""
    if reviews := demand_review.from_env():
        reviews.available()


def summary(caller: Caller) -> Summary:
    """The numbers on the control room's tiles."""
    cases = _cases(caller)
    rows: dict[str, Rows] = {}
    for owner in _owners(caller):
        rows |= rows_by_case(_state(), owner)
    still_open = [case for case in cases if case.status != "close"]
    today = datetime.now(UTC).date()
    opened_today = [case for case in cases if case.opened_at.date() == today]
    waiting = [case for case in still_open if case.status == "wait_for_person" and case.decision is None]
    return Summary(
        open_cases=len(still_open), approvals_waiting=len(waiting),
        agents_at_work=sum(agents_at_work(rows.get(case.id, {})) for case in still_open),
        cost_today_usd=round(sum(cost_of(rows.get(case.id, {})) for case in opened_today), 6))


def list_cases(caller: Caller, status: Step | None) -> CaseList:
    """The live cases and the caller's own replay cases, of one status or of all."""
    return CaseList(cases=[summary_of(case) for case in _cases(caller) if status in (None, case.status)])


def read_case(caller: Caller, case_id: str) -> Case:
    """One whole case. ``NotFound`` when there is none that the caller may see. A ticket in Jira is asked
    how it is doing."""
    return action_desk.with_outcome(_case(caller, case_id))


def board(caller: Caller, case_id: str) -> Board:
    """The live board of one case. Cheap: the page asks about once a second while a case runs."""
    case = _case(caller, case_id)
    return board_of(case, rows_of(_state(), case))


def _owners(caller: Caller) -> list[str]:
    """Whose cases this caller may see: the organisation's, and their own."""
    return [ORG, caller.owner] if caller.owner else [ORG]


def _cases(caller: Caller) -> list[Case]:
    """Every case the caller may see, newest first."""
    mine = [store.cases_of(_state(), owner) for owner in _owners(caller)]
    return sorted((case for cases in mine for case in cases), key=lambda case: case.opened_at, reverse=True)


def _case(caller: Caller, case_id: str) -> Case:
    for owner in _owners(caller):
        case = store.read(_state(), owner, case_id)
        if case is not None and caller.may_see(case):
            return case
    raise NotFound(case_id)
