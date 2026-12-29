"""The replay button: which month comes next, whose budget pays, and what is refused in plain words."""

from __future__ import annotations

import time
from typing import Any

import pytest

from agentic_reporting.core.day_budget import MemoryBudget, today
from agentic_reporting.core.ratelimit import MemoryRateLimiter
from agentic_reporting.core.refusals import LimitReached, NotNow
from agentic_reporting.core.store.memory import MemoryStore
from agentic_reporting.workflows.tower import caps, replays
from agentic_reporting.workflows.tower.replays import Replays
from agentic_reporting.workflows.tower.runs import Runs

ASHA, RAVI = "u:asha", "u:ravi"
ONE, TWO = "u:visitor-0123456789abcdef", "u:visitor-fedcba9876543210"
MONTHS = ["2013-06", "2013-07", "2013-09"]


class Machine:
    """Notes every execution that is started."""

    def __init__(self) -> None:
        self.started: list[tuple[str, dict[str, Any]]] = []

    def start(self, name: str, data: dict[str, Any]) -> None:
        self.started.append((name, data))


class NoRate:
    """A rate limiter that lets everything through."""

    def allow(self, owner: str, name: str, limit: int, window_s: int) -> tuple[bool, int]:
        return True, 0


@pytest.fixture
def machine() -> Machine:
    return Machine()


class Clock:
    """A clock that a test moves by hand."""

    def __init__(self) -> None:
        self.now = time.time()

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def button(machine: Machine, clock: Clock) -> Replays:
    state = MemoryStore(clock)
    return Replays(state, Runs(state, machine), lambda: MONTHS, NoRate(), MemoryBudget(10, 5.0))


def spend(button: Replays, owner: str, usd: float) -> None:
    book = caps.book_of(owner)
    button.state.add(book.owner, book.kind, today(), {"usd": usd})


def test_a_press_starts_one_look_that_belongs_to_who_pressed(button: Replays, machine: Machine) -> None:
    started = button.start(ASHA, None)
    assert machine.started == [(started.run_id, {"go": "watch", "month": "2013-06", "run": started.run_id,
                                                 "owner": ASHA})]


def test_without_a_month_the_next_one_in_turn_is_replayed(button: Replays) -> None:
    assert [button.start(ASHA, None).month for _ in range(4)] == [*MONTHS, "2013-06"]
    assert button.start(RAVI, None).month == "2013-06"                   # everybody has their own turn


def test_the_turn_goes_on_after_a_month_that_was_asked_for(button: Replays) -> None:
    button.start(ASHA, "2013-07")
    assert button.start(ASHA, None).month == "2013-09"


def test_the_warm_up_does_not_use_up_a_turn(button: Replays) -> None:
    assert button.start(ASHA, None, keeps_turn=True).month == "2013-06"
    assert button.start(ASHA, None).month == "2013-06"                   # the first press of the demo
    assert button.start(ASHA, None, keeps_turn=True).month == "2013-07"
    assert button.start(ASHA, None).month == "2013-07"


def test_a_new_sitting_starts_with_the_first_month(button: Replays, clock: Clock) -> None:
    button.start(ASHA, None)
    clock.now += 50 * 60
    assert button.start(ASHA, None).month == "2013-07"                   # the same sitting
    clock.now += 61 * 60
    assert button.start(ASHA, None).month == "2013-06"


def test_a_month_without_a_change_is_refused_and_starts_nothing(button: Replays, machine: Machine) -> None:
    with pytest.raises(NotNow, match="In August 2013 no sales were outside their forecast range"):
        button.start(ASHA, "2013-08")
    assert machine.started == []


def test_no_month_at_all_is_said_in_words(button: Replays) -> None:
    empty = Replays(button.state, button.runs, list, NoRate(), None)
    with pytest.raises(NotNow, match="no month"):
        empty.start(ASHA, None)


def test_visitors_share_one_daily_cap(button: Replays) -> None:
    spend(button, ONE, caps.USD_A_DAY)
    with pytest.raises(LimitReached, match="Today's replays for visitors are used up"):
        button.start(TWO, None)
    button.start(ASHA, None)                                             # a signed-in person has their own


def test_a_signed_in_person_has_a_daily_cap_of_their_own(button: Replays) -> None:
    spend(button, ASHA, caps.USD_A_DAY)
    with pytest.raises(LimitReached, match="Your replays for today are used up"):
        button.start(ASHA, None)
    button.start(RAVI, None)


def test_the_one_cap_of_everybody_holds_too(button: Replays) -> None:
    button.budget.spend(5.0)
    with pytest.raises(LimitReached, match="everybody together"):
        button.start(ASHA, None)


def test_the_fourth_press_in_a_minute_waits(button: Replays) -> None:
    quick = Replays(button.state, button.runs, button.months, MemoryRateLimiter(clock=lambda: 600.0),
                    button.budget)
    for visitor in (ONE, TWO, ONE):
        quick.start(visitor, None)
    with pytest.raises(LimitReached, match="Try again in 60 seconds"):
        quick.start(TWO, None)


def test_nothing_starts_while_the_product_is_switched_off(button: Replays, machine: Machine) -> None:
    off = Replays(button.state, button.runs, button.months, NoRate(), button.budget, paused=True)
    with pytest.raises(LimitReached, match="switched off"):
        off.start(ASHA, None)
    assert machine.started == []


def test_where_the_tower_is_off_the_button_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TOWER_STATE_MACHINE_ARN", raising=False)
    with pytest.raises(NotNow, match="switched off here"):
        replays.replays_from_env()
