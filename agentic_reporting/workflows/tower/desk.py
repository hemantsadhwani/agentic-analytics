"""What the tower's routes ask for: replays, the control room, cases and their live board.

Each function is one route's whole work (``api/routes/tower.py``). The route has checked the role and
the shape. This desk keeps the owner rule (``Caller.may_see``): a case of somebody else is ``NotFound``.
"""

from __future__ import annotations

from agentic_reporting.workflows.tower.caller import Caller
from agentic_reporting.workflows.tower.records import Case, Step
from agentic_reporting.workflows.tower.views import Board, CaseList, ReplayStarted, Summary


def start_replay(caller: Caller, month: str | None) -> ReplayStarted:
    """Start one replay run that belongs to ``caller``. No month: the first one they did not use today.
    ``LimitReached`` when their daily cap is used up."""
    raise NotImplementedError("built by stream BE1")


def warm_up(caller: Caller) -> ReplayStarted:
    """Wake the functions and the graph database, and start one replay run for this approver."""
    raise NotImplementedError("built by stream BE1")


def summary(caller: Caller) -> Summary:
    """The numbers on the control room's tiles."""
    raise NotImplementedError("built by stream BE1")


def list_cases(caller: Caller, status: Step | None) -> CaseList:
    """The live cases and the caller's own replay cases, of one status or of all."""
    raise NotImplementedError("built by stream BE1")


def read_case(caller: Caller, case_id: str) -> Case:
    """One whole case. ``NotFound`` when there is none that the caller may see."""
    raise NotImplementedError("built by stream BE1")


def board(caller: Caller, case_id: str) -> Board:
    """The live board of one case. Cheap: the page asks about once a second while a case runs."""
    raise NotImplementedError("built by stream BE1")
