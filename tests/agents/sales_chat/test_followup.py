"""Follow-up rules 2a-2d (ADR-0021): pure code, no model, no store.

Each rule has a passing case, and the cases that break a naive text replacement: a value
inside a longer value, a value named twice, a question with no "?", a time phrase inside a
comparison. When a rewrite cannot be proved right by the re-check, the bot must ask.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from session_helpers import make_db, needs_aw

from agentic_reporting.agents.sales_chat import followup
from agentic_reporting.agents.sales_chat.chat import knowledge
from agentic_reporting.agents.sales_chat.followup import CANNOT, rewrite

MARGIN_OPTIONS = [{"label": "Total gross margin (USD)", "metric": "total_gross_margin"},
                  {"label": "Gross margin (% of sales)", "metric": "gross_margin_pct"}]


@pytest.fixture
def kb(tmp_path: Path) -> tuple[Any, Any]:
    return knowledge(make_db(tmp_path))


def last(q: str, status: str = "answered", options: list | None = None,
         choice: str | None = None) -> dict[str, Any]:
    return {"standalone": q, "status": status, "options": options or [], "metric_choice": choice}


def rw(kb: tuple[Any, Any], prev: dict[str, Any] | None, message: str) -> followup.FollowUp:
    return rewrite(message, prev, *kb)


# --- 2b: changing a slot -------------------------------------------------------------------

@pytest.mark.parametrize("prev, message, want", [
    ("What were internet sales in Canada in 2013?", "and France?",
     "What were internet sales in France in 2013?"),
    ("What were internet sales in Canada in 2013?", "what about 2012?",
     "What were internet sales in Canada in 2012?"),
    ("What were internet sales in Canada last month?", "and in 2012?",
     "What were internet sales in Canada in 2012?"),
    ("What were internet sales in Canada in 2013?", "and Red?",
     "What were internet sales in Canada in 2013, for Red?"),
    ("Internet sales in Canada", "and in 2013?", "Internet sales in Canada, in 2013"),
    ("What were internet sales in Canada in the last 10 days?", "and in 2013?",
     "What were internet sales in Canada in 2013?"),
    ("Internet sales by sales territory group in 2013", "and Red?",
     "Internet sales by sales territory group in 2013, for Red"),
    ("What were internet sales in Canada this quarter vs last year?", "and France?",
     "What were internet sales in France this quarter vs last year?"),
])
def test_slot_change(kb: Any, prev: str, message: str, want: str) -> None:
    f = rw(kb, last(prev), message)
    assert (f.rule, f.standalone, f.clarify) == ("slot", want, None)
    assert f.note.startswith("Carried over your last question")


def test_a_value_inside_a_longer_value_is_not_touched(kb: Any) -> None:
    # A naive replace of "Red" would break the product name "Road-150 Red, 44".
    f = rw(kb, last("Internet sales of Road-150 Red, 44 in 2013?"), "and Black?")
    assert f.standalone == "Internet sales of Road-150 Red, 44 in 2013, for Black?"


@needs_aw
def test_bikes_inside_mountain_bikes(kb: Any) -> None:
    q = "What was the profit on Mountain Bikes in 2013?"
    assert rw(kb, last(q), "and for Bikes?").standalone == \
        "What was the profit on Mountain Bikes in 2013, for Bikes?"     # category: a new column
    assert rw(kb, last(q), "and Road Bikes?").standalone == \
        "What was the profit on Road Bikes in 2013?"                     # same column: replaced


@pytest.mark.parametrize("prev, message", [
    ("What were internet sales in Canada in 2013, for Canada?", "and France?"),   # named twice
    ("What were internet sales in Canada this quarter vs last year?", "and last quarter?"),
    ("What were internet sales in Canada and France in 2013?", "and Northwest?"),
    ("What were internet sales in Canada in 2013?", "and not France?"),
    ("What were internet sales in Canada in 2013?", "and France and Northwest?"),
])
def test_unsafe_slot_changes_ask_instead(kb: Any, prev: str, message: str) -> None:
    f = rw(kb, last(prev), message)
    assert f.rule == "cannot" and f.clarify is not None and f.clarify.status == "clarify"
    assert f.clarify.text == CANNOT and f.clarify.options[0]["rephrase"] == prev


def test_time_words_that_cannot_be_found_exactly_are_not_guessed(kb: Any) -> None:
    # "2013" sits after the value, and once more in the text: two places, so no guess.
    f = rw(kb, last("What were internet sales in 2013 in Canada, in 2013?"), "and 2012?")
    assert f.rule == "cannot"


def test_the_recheck_drops_a_wrong_rewrite(kb: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    # Break the text edit on purpose: the re-check must catch it and the bot must ask.
    monkeypatch.setattr(followup.carry_over, "change_slots", lambda prev, ps, m, ms: prev)
    f = rw(kb, last("What were internet sales in Canada in 2013?"), "and France?")
    assert f.rule == "cannot"
    monkeypatch.setattr(followup.carry_over, "change_slots",
                        lambda prev, ps, m, ms: prev.replace("Canada", "France, Northwest"))
    assert rw(kb, last("What were internet sales in Canada in 2013?"), "and France?").rule == \
        "cannot"


def test_only_an_answered_last_turn_carries(kb: Any) -> None:
    for status in ("refused", "not_understood", "unavailable"):
        f = rw(kb, last("What were internet sales in Canada in 2013?", status), "and France?")
        assert f.rule == "cannot"


# --- 2c: changing the metric ---------------------------------------------------------------

def test_metric_change(kb: Any) -> None:
    f = rw(kb, last("What were internet sales in Canada in 2013?"), "what about internet orders?")
    assert (f.rule, f.standalone) == ("metric", "What were internet orders in Canada in 2013?")
    f = rw(kb, last("What were internet sales in Canada in 2013?"), "and margin?")
    assert f.standalone == "What were margin in Canada in 2013?"     # it will ask back, as asked


def test_metric_words_not_in_one_run_ask_instead(kb: Any) -> None:
    f = rw(kb, last("What were internet Canada sales in 2013?"), "what about internet orders?")
    assert f.rule == "cannot"


def test_a_complete_question_inherits_nothing(kb: Any) -> None:
    for q in ("What were internet sales in 2013?", "And what were internet sales in 2013?",
              "Internet orders in France last month"):
        f = rw(kb, last("What were internet sales in Canada in 2013?"), q)
        assert (f.rule, f.standalone, f.clarify) == ("new", q, None)


def test_no_last_turn_means_no_carry_over(kb: Any) -> None:
    assert rw(kb, None, "and France?").standalone == "and France?"


# --- 2a: picking an option -----------------------------------------------------------------

@pytest.mark.parametrize("message, metric", [
    ("2", "gross_margin_pct"), ("option 2", "gross_margin_pct"), ("the second one", "gross_margin_pct"),
    ("percent", "gross_margin_pct"), ("1", "total_gross_margin"), ("dollars", "total_gross_margin"),
    ("Total gross margin (USD)", "total_gross_margin"),
])
def test_option_pick_by_number_or_word(kb: Any, message: str, metric: str) -> None:
    q = "What was the margin in Canada in 2013?"
    f = rw(kb, last(q, "clarify", MARGIN_OPTIONS), message)
    assert (f.rule, f.standalone, f.metric) == ("option", q, metric)


@pytest.mark.parametrize("message", ["3", "gross margin", "the fifth one"])
def test_no_pick_when_unclear(kb: Any, message: str) -> None:
    f = rw(kb, last("What was the margin in Canada in 2013?", "clarify", MARGIN_OPTIONS), message)
    assert f.rule != "option"


def test_a_rephrase_option_is_asked_as_written(kb: Any) -> None:
    opts = [{"label": "Northwest (sales territory region)",
             "rephrase": "Internet sales in the Northwest last month"}]
    f = rw(kb, last("Internet sales in the North West last month", "not_understood", opts),
           "Northwest")
    assert (f.rule, f.standalone) == ("option", "Internet sales in the Northwest last month")


def test_the_picked_metric_is_carried_by_a_slot_change(kb: Any) -> None:
    f = rw(kb, last("What was the margin in Canada in 2013?", choice="gross_margin_pct"),
           "and 2012?")
    assert (f.standalone, f.metric) == ("What was the margin in Canada in 2012?",
                                        "gross_margin_pct")


@needs_aw
def test_a_forecast_follow_up_is_text_like_any_other(kb: Any) -> None:
    f = rw(kb, last("What is the forecast for Bikes in Germany next quarter?"), "and for France?")
    assert f.standalone == "What is the forecast for Bikes in France next quarter?"
    f = rw(kb, last("What is the forecast for Bikes in Germany next quarter?"), "and next month?")
    assert f.standalone == "What is the forecast for Bikes in Germany next month?"
