"""The step that asks the demand agent: a case never stops because that agent is slow, busy or down."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agentic_reporting.core.demand_review.errors import AgentUnavailable
from agentic_reporting.workflows.tower import review
from agentic_reporting.workflows.tower.review import NO_ANSWER, ask

CASE = SimpleNamespace(series="Bikes", month="2013-06", trace_id="0" * 32)


def view(state: str = "working", verdict: Any = None, refusal: Any = None, sign_off: Any = None) -> Any:
    """What the sales side shows of a review that ``CASE`` asked for."""
    return SimpleNamespace(id="t-1", state=state, verdict=verdict, refusal=refusal, sign_off=sign_off,
                           trace_id=CASE.trace_id)


def answer(monkeypatch: pytest.MonkeyPatch, first: Any,
           later: Any = None) -> tuple[review.Answer, list[float]]:
    """The step's answer when the agent says ``first`` at once and ``later`` each time after."""
    slept: list[float] = []
    monkeypatch.setattr(review, "ask_for_tower", lambda reviews, wanted: first)
    return ask(SimpleNamespace(one=lambda rid, viewer: later), CASE, slept.append), slept


def test_an_agent_that_never_ends_is_given_up_after_three_minutes(monkeypatch: pytest.MonkeyPatch) -> None:
    got, slept = answer(monkeypatch, view(), view())
    assert (got.said, got.review, sum(slept)) == (NO_ANSWER, None, 180.0)


def test_the_verdict_is_taken_as_soon_as_it_is_there(monkeypatch: pytest.MonkeyPatch) -> None:
    verdict = SimpleNamespace(verdict="re_evaluate", champion="AutoETS", cost_usd=0.0004)
    got, slept = answer(monkeypatch, view(), view("input_required", verdict))
    assert len(slept) == 1
    assert got.review.verdict == "re_evaluate"
    assert got.said.endswith("A demand planner has not signed this yet. The case goes on.")


def test_only_the_case_that_asked_pays_for_the_review(monkeypatch: pytest.MonkeyPatch) -> None:
    done = view("completed", SimpleNamespace(verdict="keep", champion="AutoETS", cost_usd=0.0004))
    assert answer(monkeypatch, done)[0].cost_usd == 0.0004
    done.trace_id = "1" * 32                       # another replay of this month asked for it today
    assert answer(monkeypatch, done)[0].cost_usd == 0.0


def test_a_refusal_is_said_in_the_agents_words(monkeypatch: pytest.MonkeyPatch) -> None:
    refusal = SimpleNamespace(message="40 reviews a day is the most.")
    got, _ = answer(monkeypatch, view("rejected", refusal=refusal))
    assert (got.said, got.review) == ("The demand agent refused: 40 reviews a day is the most.", None)


def test_an_agent_that_is_down_does_not_stop_the_case(monkeypatch: pytest.MonkeyPatch) -> None:
    def down(reviews: Any, wanted: Any) -> Any:
        raise AgentUnavailable("no route")
    monkeypatch.setattr(review, "ask_for_tower", down)
    assert ask(SimpleNamespace(), CASE, lambda seconds: None).said == NO_ANSWER
