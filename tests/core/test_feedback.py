"""Feedback in the state table: kept once, counted by week, a thumb replaced and never named by a session."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agentic_reporting.core import feedback, ops
from agentic_reporting.core.feedback_record import Feedback, Subject
from agentic_reporting.core.refusals import LimitReached, NotFound
from agentic_reporting.core.store import StateStore, store_from_env
from agentic_reporting.workflows.tower import store as cases

TRACE = "ab" * 16
SESSION = "u:visitor-0123456789abcdef"
ANSWER = Subject(kind="answer", id=TRACE)
CASE = Subject(kind="case", id="C-0412")
SEEN = {"route": "sql", "status": "answered", "trace": {"trace_id": TRACE, "spans": []},
        "calls_by_prompt": [{"agent": "sales_chat", "prompt": "answer", "hash": "3bf86decccff",
                             "model": "google.gemma-3-12b-it", "calls": 1, "cost_usd": 0.001}]}


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> StateStore:
    monkeypatch.setenv("STATE_STORE", f"sqlite:///{(tmp_path / 'state.sqlite').as_posix()}")
    monkeypatch.setenv("AR_RELEASE", "release-abc1234")
    monkeypatch.setattr(cases, "read", lambda state, owner, case_id: None)
    opened = store_from_env()
    assert opened is not None
    return opened


def a_signal(number: int = 1, at: str = "2026-12-29T20:30:00Z", **changes: Any) -> Feedback:
    return Feedback.model_validate({
        "id": f"f-{number}", "at": at, "signal": "approve", "subject": {"kind": "case", "id": "C-0412"},
        "agent": "action", "release": "release-abc1234", "by": "u:ana", **changes})


def counts() -> list[tuple[str, str, int]]:
    return [(row.week, row.signal, row.count) for row in feedback.week_counts()]


def test_the_same_id_twice_is_kept_and_counted_once(store: StateStore) -> None:
    feedback.record(a_signal())
    feedback.record(a_signal(at="2026-12-30T01:00:00Z"))
    assert counts() == [("2026-12-28", "approve", 1)]
    assert feedback.of_day(store, date(2026, 12, 29)) == [a_signal()]
    assert feedback.of_day(store, date(2026, 12, 30)) == []


def test_weeks_are_counted_newest_first_over_all_agents(store: StateStore) -> None:
    feedback.record(a_signal(1, "2026-12-27T23:59:59Z"))
    feedback.record(a_signal(2, "2026-12-28T00:00:00Z"))
    feedback.record(a_signal(3, agent="report"))
    feedback.record(a_signal(4, signal="dismiss", reason="not_a_real_change", agent=None))
    assert counts() == [("2026-12-28", "approve", 2), ("2026-12-28", "dismiss", 1),
                        ("2026-12-21", "approve", 1)]


def test_an_agent_with_a_dot_in_its_name_is_counted(store: StateStore) -> None:
    feedback.record(a_signal(agent="sales.chat"))
    assert [count for _, _, count in counts()] == [1]


def test_every_signal_of_a_long_day_is_read(store: StateStore) -> None:
    for number in range(205):
        feedback.record(a_signal(number))
    assert len(feedback.of_day(store, date(2026, 12, 29))) == 205


def test_without_a_store_a_signal_is_dropped_and_a_thumb_is_refused() -> None:
    feedback.record(a_signal())
    assert feedback.week_counts() == []
    with pytest.raises(NotFound):
        feedback.thumb("thumb_up", ANSWER, "u:ana")


def test_a_store_that_is_down_loses_the_signal_and_not_the_work(
        store: StateStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def down(*_: Any) -> bool:
        raise OSError("the table is down")
    monkeypatch.setattr(store, "put", down)
    feedback.record(a_signal())
    assert '"event": "feedback_lost"' in capsys.readouterr().out


def test_a_thumb_carries_what_made_the_answer(store: StateStore) -> None:
    ops.record(store, SEEN, seconds=1.0)
    kept = feedback.thumb("thumb_up", ANSWER, "u:ana")
    (record,) = feedback.of_day(store, datetime.now(UTC).date())
    assert (record.id, record.by, record.agent, record.trace_id) == (kept.id, "u:ana", "sales_chat", TRACE)
    assert (record.release, record.model) == ("release-abc1234", "google.gemma-3-12b-it")
    assert record.prompt is not None and record.prompt.name == "answer"


def test_a_second_thumb_replaces_the_first(store: StateStore) -> None:
    ops.record(store, SEEN, seconds=1.0)
    first = feedback.thumb("thumb_up", ANSWER, "u:ana")
    assert feedback.thumb("thumb_up", ANSWER, "u:ana") == first
    assert feedback.thumb("thumb_down", ANSWER, "u:ana") == first
    assert [(signal, count) for _, signal, count in counts()] == [("thumb_down", 1)]
    assert [r.signal for r in feedback.of_day(store, datetime.now(UTC).date())] == ["thumb_down"]


def test_each_visitor_session_has_its_own_thumb_and_no_record_names_a_session(store: StateStore) -> None:
    ops.record(store, SEEN, seconds=1.0)
    feedback.thumb("thumb_up", ANSWER, SESSION)
    feedback.thumb("thumb_up", ANSWER, "u:visitor-fedcba9876543210")
    kept = feedback.of_day(store, datetime.now(UTC).date())
    assert [record.by for record in kept] == ["visitor", "visitor"]
    assert "0123456789abcdef" not in "".join(record.to_json_line() for record in kept)


def test_visitors_thumbs_have_a_daily_cap_and_a_persons_have_not(
        store: StateStore, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(feedback, "VISITOR_THUMBS_A_DAY", 1)
    ops.record(store, SEEN, seconds=1.0)
    feedback.thumb("thumb_up", ANSWER, SESSION)
    with pytest.raises(LimitReached):
        feedback.thumb("thumb_down", ANSWER, SESSION)
    assert [(signal, count) for _, signal, count in counts()] == [("thumb_up", 1)]
    feedback.thumb("thumb_down", ANSWER, "u:ana")


def test_a_visitor_thumbs_their_own_replay_case_and_nobody_elses(
        store: StateStore, monkeypatch: pytest.MonkeyPatch) -> None:
    case = SimpleNamespace(finding=object(), trace_id=TRACE, release="release-abc1234")
    monkeypatch.setattr(cases, "read", lambda state, owner, case_id: case if owner == SESSION else None)
    feedback.thumb("thumb_down", CASE, SESSION)
    (record,) = feedback.of_day(store, datetime.now(UTC).date())
    assert (record.agent, record.by, record.trace_id) == ("investigation", "visitor", TRACE)
    with pytest.raises(NotFound):
        feedback.thumb("thumb_down", CASE, "u:ravi")


@pytest.mark.parametrize("subject", [ANSWER, CASE, Subject(kind="report", id="r-1")])
def test_a_thumb_about_something_unknown_is_not_found(store: StateStore, subject: Subject) -> None:
    with pytest.raises(NotFound):
        feedback.thumb("thumb_up", subject, "u:ana")
