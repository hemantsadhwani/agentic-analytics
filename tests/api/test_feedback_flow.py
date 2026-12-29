"""Feedback end to end, offline: an answer is given, then somebody or some code says something."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("opentelemetry.sdk")

from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from session_helpers import Q_CANADA, make_db, make_deps

from agentic_reporting.agents.sales_chat.session import ask_as
from agentic_reporting.api.demo_api import Demo, DemoSetup, MemoryBudget
from agentic_reporting.core import feedback, metrics, ops, tracing
from agentic_reporting.core.feedback_record import Feedback, Subject
from agentic_reporting.core.identity import User
from agentic_reporting.core.store import store_from_env


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    monkeypatch.setenv("STATE_STORE", f"sqlite:///{(tmp_path / 'state.sqlite').as_posix()}")
    tracing.set_exporter(InMemorySpanExporter())
    yield store_from_env()
    tracing.reset()


def kept_today(store: Any) -> list[Feedback]:
    return feedback.of_day(store, datetime.now(UTC).date())


def test_a_visitors_answer_can_be_thumbed_by_its_trace_id(store: Any, tmp_path: Path) -> None:
    demo = Demo(DemoSetup(make_db(tmp_path), "fake", "fake", MemoryBudget(10, 1.0)))
    demo.sql_p = tracing.wrap(demo.sql_p)              # the fake models are not traced on their own
    code, answer = demo.ask({"question": "Internet sales by sales territory group in Q3 2013"})
    assert code == 200 and answer["status"] == "answered"
    feedback.thumb("thumb_down", Subject(kind="answer", id=answer["trace"]["trace_id"]), "")
    (thumb,) = [record for record in kept_today(store) if record.signal == "thumb_down"]
    assert thumb.prompt is not None
    assert (thumb.agent, thumb.prompt.name) == ("sales_chat", "sql_writer")


def test_an_unknown_word_leaves_a_refusal_without_the_word(store: Any, tmp_path: Path) -> None:
    demo = Demo(DemoSetup(make_db(tmp_path), "fake", "fake", MemoryBudget(10, 1.0)))
    assert demo.ask({"question": "Internet sales in Zanzibar in 2013"})[1]["status"] == "not_understood"
    (refused,) = kept_today(store)
    assert (refused.signal, refused.reason) == ("refused", "not_understood")
    assert "anzibar" not in refused.to_json_line()


def test_no_i_meant_is_kept_about_the_answer_it_corrects(store: Any, tmp_path: Path) -> None:
    asha, deps = User("asha"), make_deps(make_db(tmp_path), store=store)
    with metrics.answering() as seen:
        first = ask_as(asha, Q_CANADA, deps)
        seen.update(route=first.answer.route, status=first.status)
    ops.record(store, seen, seconds=1.0)
    ask_as(asha, "No, I meant France", deps, thread=first.thread)
    (kept,) = kept_today(store)
    assert (kept.signal, kept.by, kept.subject.id) == ("correction", "u:asha", seen["trace"]["trace_id"])
