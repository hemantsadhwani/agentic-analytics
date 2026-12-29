"""A review that the control tower asks for, across both agents (ADR-0036, amended 29 Dec 2026)."""

from __future__ import annotations

from typing import Any

import pytest
from test_demand_interop import OUTSIDE, RAVI, SIGNED, World, ask, decide, pytestmark, read  # noqa: F401

from agentic_reporting.core.demand_review import ReviewAsk
from agentic_reporting.core.demand_review.tower import ask_for_tower

TRACE = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def w() -> World:
    return World()


def tower_asks(w: World, month: tuple[str, str] = SIGNED) -> Any:
    return ask_for_tower(w.reviews, ReviewAsk(*month, trace_id=TRACE))


def test_the_tower_asks_with_one_narrow_token_and_its_own_name(w: World) -> None:
    opened = tower_asks(w)
    assert w.minted.asked == ["review.request.tower"]
    assert w.queue == [(opened.id, TRACE)]
    assert w.records.get("org", "demand_review", opened.id)["requested_by"] == "system:tower"


def test_a_verdict_that_waits_is_signed_by_a_planner_on_the_page_as_today(w: World) -> None:
    rid = tower_asks(w).id
    w.run_worker()
    assert read(w, rid)["state"] == "input_required"                     # anybody may read it
    assert read(w, rid, w.person("nobody-sub"))["sign_block"] == "not_a_planner"
    signed = decide(w, rid, w.person(RAVI, "demand-planner"))
    assert signed.status_code == 200, signed.text
    assert signed.json()["review"]["state"] == "completed"


def test_any_other_verdict_is_complete_at_once(w: World) -> None:
    rid = tower_asks(w, OUTSIDE).id
    assert w.run_worker() == ["TASK_STATE_COMPLETED"]
    assert read(w, rid)["verdict"]["verdict"] == "watch"


@pytest.mark.parametrize("month", [SIGNED, OUTSIDE])
def test_the_same_month_is_reviewed_once_a_day(w: World, month: tuple[str, str]) -> None:
    first = tower_asks(w, month)
    assert tower_asks(w, month).id == first.id                            # it runs
    w.run_worker()
    w.later()
    assert tower_asks(w, month).id == first.id                            # it waits, or is complete
    assert w.queue == []


def test_a_completed_review_of_yesterday_is_asked_again(w: World) -> None:
    first = tower_asks(w, OUTSIDE)
    w.run_worker()
    w.later(86_400)
    assert tower_asks(w, OUTSIDE).id != first.id


def test_a_review_that_waits_for_a_planner_is_never_replaced_by_the_tower(w: World) -> None:
    waiting = ask(w, w.person("asha-sub"), *SIGNED)
    w.run_worker()
    other_side = w.sales_side(type(w.records)(clock=w.clock))              # it does not know that review
    adopted = ask_for_tower(other_side, ReviewAsk(*SIGNED, trace_id=TRACE))
    assert adopted.id == waiting["id"] and adopted.state == "input_required"
    assert w.queue == []
