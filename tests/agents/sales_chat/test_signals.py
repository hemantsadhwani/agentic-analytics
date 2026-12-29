"""What code notices about a chat answer: the reason comes from the answer's own fields."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentic_reporting.agents.investigation.limits import CapReached, Meter, caps
from agentic_reporting.agents.sales_chat import signals
from agentic_reporting.agents.sales_chat.chat import ChatAnswer
from agentic_reporting.core import feedback, ops
from agentic_reporting.core.store import store_from_env

TRACE = "cd" * 16


def noticed(status: Any = "answered", **fields: Any) -> list[tuple[str, str | None]]:
    return [tuple(found) for found in signals.signals_of(ChatAnswer(status, "q", "t", **fields))]


@pytest.mark.parametrize(("fields", "expected"), [
    ({}, []),
    ({"check": {"ok": True, "unsupported": []}}, []),
    ({"status": "clarify"}, []),
    ({"status": "limited"}, [("limit_hit", None)]),
    ({"status": "refused"}, [("refused", "not_allowed")]),
    ({"status": "refused", "check": {"ok": False, "guard": "prompt_order"}}, [("refused", "unsafe_text")]),
    ({"status": "refused", "route": "forecast"}, [("refused", "no_data")]),
    ({"status": "not_understood"}, [("refused", "not_understood")]),
    ({"status": "not_understood", "route": "documents"}, [("refused", "no_data")]),
    ({"check": {"ok": False, "unsupported": ["42"]}}, [("check_failed", "wrong_number")]),
    ({"check": {"ok": False, "wrong_period": ["2012"]}}, [("check_failed", "wrong_period")]),
    ({"check": {"ok": False, "ungrounded": ["x"]}}, [("check_failed", "no_source")]),
    ({"check": {"ok": False, "bad_citations": ["n9"]}}, [("check_failed", None)]),
    ({"sql_repaired": True}, [("repair_used", "wrong_query")]),
    ({"tool": {"repaired": True}}, [("repair_used", "wrong_query")]),
    ({"route": "investigate", "answer_mode": "model"}, []),
    ({"route": "investigate", "answer_mode": "code"}, [("check_failed", None)]),
])
def test_the_answers_own_fields_give_the_signal(fields: dict[str, Any], expected: list[Any]) -> None:
    assert noticed(**fields) == expected


@pytest.mark.parametrize("kind", ["calls", "usd"])
def test_a_limit_that_cut_off_an_investigation_is_named(kind: str) -> None:
    meter = Meter(caps())
    meter.calls = meter.caps.model_calls if kind == "calls" else 0
    meter.cost_usd = meter.caps.usd if kind == "usd" else 0.0
    with pytest.raises(CapReached) as stopped:
        meter.check()
    note = f"Sales by country (t1): stopped: {stopped.value}"
    fields = {"route": "investigate", "answer_mode": "code", "investigation": {"unfinished": [note]}}
    assert noticed(**fields) == [("limit_hit", kind)]


def test_a_part_that_came_too_late_hit_the_deadline() -> None:
    late = ["Sales (t1): did not finish within 9 s", "the summary (the time limit passed)"]
    assert noticed(investigation={"unfinished": late}) == [("limit_hit", "deadline")]


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    monkeypatch.setenv("STATE_STORE", f"sqlite:///{(tmp_path / 'state.sqlite').as_posix()}")
    return store_from_env()


def test_an_answers_signals_are_kept_once_with_what_made_it(store: Any) -> None:
    seen = {"route": "investigate", "trace": {"trace_id": TRACE, "spans": []}}
    answer = ChatAnswer("answered", "why?", "t", check={"ok": False, "unsupported": ["42"]})
    for _ in range(2):
        signals.keep(answer, seen, ops.record(store, seen, seconds=1.0))
    (kept,) = feedback.of_day(store, datetime.now(UTC).date())
    assert (kept.signal, kept.agent, kept.subject.id, kept.by) == (
        "check_failed", "investigation", TRACE, "system:chat")


def test_an_answer_without_a_trace_is_named_by_its_operations_key(store: Any) -> None:
    key = ops.record(store, {"route": "none"}, seconds=0.1)
    signals.keep(ChatAnswer("limited", "q", "Too many questions."), {"route": "none"}, key)
    (kept,) = feedback.of_day(store, datetime.now(UTC).date())
    assert (kept.subject.id, kept.trace_id, kept.signal) == (key, None, "limit_hit")


def test_a_correction_is_about_the_answer_before_it(store: Any) -> None:
    ops.record(store, {"route": "sql", "trace": {"trace_id": TRACE, "spans": []}}, seconds=1.0)
    last = {"trace_id": TRACE, "route": "sql"}
    signals.keep_correction("And in France?", last, "u:ana")
    signals.keep_correction("No, I meant gross margin", None, "u:ana")
    assert feedback.week_counts() == []
    signals.keep_correction("No, I meant gross margin", last, "u:ana")
    (kept,) = feedback.of_day(store, datetime.now(UTC).date())
    assert (kept.signal, kept.subject.id, kept.agent, kept.by) == ("correction", TRACE, "sales_chat", "u:ana")
