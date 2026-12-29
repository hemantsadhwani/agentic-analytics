"""Who may see and decide a case, and that every step of the workflow has a function."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from agentic_reporting.workflows.tower import steps
from agentic_reporting.workflows.tower.caller import Caller
from agentic_reporting.workflows.tower.records import PATHS, Case, Replay, open_case
from agentic_reporting.workflows.tower.sighting import RangeMiss
from agentic_reporting.workflows.tower.views import summary_of

VISITOR = "u:visitor-0123456789abcdef"


def a_case(owner: str = "") -> Case:
    return open_case(RangeMiss(series="total", month="2013-06", forecast=11505, actual=9662),
                     trace_id="trace-0001", release="local", opened_at=datetime(2026, 12, 29, tzinfo=UTC),
                     replay=Replay(run="r-1", owner=owner) if owner else None)


@pytest.mark.parametrize(("caller", "owner", "sees", "decides"), [
    (Caller(), "", True, False),                                       # a live case is everybody's to see
    (Caller("u:asha"), "", True, False),
    (Caller("u:asha", approver=True), "", True, True),
    (Caller(), VISITOR, False, False),                                 # a replay is its owner's
    (Caller(VISITOR), VISITOR, True, False),
    (Caller("u:asha", approver=True), VISITOR, False, False),
    (Caller("u:asha", approver=True), "u:asha", True, True),
    (Caller("u:asha"), "u:asha", True, False),
    (Caller("u:ravi", approver=True), "u:asha", False, False)])
def test_who_sees_and_who_decides(caller: Caller, owner: str, sees: bool, decides: bool) -> None:
    case = a_case(owner)
    assert (caller.may_see(case), caller.may_decide(case)) == (sees, decides)


def test_a_visitor_is_not_signed_in() -> None:
    assert [Caller(owner).signed_in for owner in ("", VISITOR, "u:asha")] == [False, False, True]


def test_the_two_runs_are_the_path_of_a_case_and_opening_the_ticket_closes_it() -> None:
    assert (*steps.FIRST_RUN, *steps.SECOND_RUN, "close") == PATHS["outside_range"]
    assert (*steps.STEPS,) == tuple(step for step in PATHS["outside_range"]
                                    if step not in ("wait_for_person", "close"))


def test_the_line_in_a_list_is_the_case_without_its_parts() -> None:
    line = summary_of(a_case("u:asha"))
    assert (line.title, line.status, line.replay_run) == (
        "All products together sold 16% under forecast in June 2013", "open", "r-1")
