"""The nightly feedback file: one line per signal of the day, and the same file however often it runs."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from agentic_reporting.core import feedback, feedback_export
from agentic_reporting.core.blobs import LocalBlobs
from agentic_reporting.core.feedback_record import Feedback, from_json_line
from agentic_reporting.core.store import StateStore, store_from_env

DAY = date(2026, 12, 29)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> StateStore:
    monkeypatch.setenv("STATE_STORE", f"sqlite:///{(tmp_path / 'state.sqlite').as_posix()}")
    opened = store_from_env()
    assert opened is not None
    return opened


def a_signal(number: int, at: str) -> Feedback:
    return Feedback.model_validate({
        "id": f"f-{number}", "at": at, "signal": "approve", "subject": {"kind": "case", "id": "C-0412"},
        "release": "release-abc1234", "by": "u:ana"})


def test_the_file_holds_the_signals_of_its_day_only(store: StateStore, tmp_path: Path) -> None:
    signals = [a_signal(1, "2026-12-28T23:59:59Z"), a_signal(2, "2026-12-29T00:00:00Z"),
               a_signal(3, "2026-12-29T23:59:59Z"), a_signal(4, "2026-12-30T00:00:00Z")]
    for signal in signals:
        feedback.record(signal)
    blobs = LocalBlobs(tmp_path)
    assert feedback_export.export_day(store, blobs, DAY) == 2
    first = blobs.get("feedback/2026-12-29.jsonl")
    assert first is not None
    assert [from_json_line(line) for line in first.decode().splitlines()] == signals[1:3]
    feedback_export.export_day(store, blobs, DAY)
    assert blobs.get("feedback/2026-12-29.jsonl") == first


def test_a_quiet_day_gives_an_empty_file(store: StateStore, tmp_path: Path) -> None:
    blobs = LocalBlobs(tmp_path)
    assert feedback_export.export_day(store, blobs, DAY) == 0
    assert blobs.get("feedback/2026-12-29.jsonl") == b""


def test_the_schedule_exports_yesterday_into_the_artifacts_bucket(
        store: StateStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    monkeypatch.setenv("ARTIFACTS_BUCKET", "aref-dev-artifacts-1")
    monkeypatch.setattr(feedback_export, "open_blobs", lambda url: opened.append(url) or LocalBlobs(tmp_path))
    done = feedback_export.handler({}, None)
    yesterday = datetime.now(UTC).date() - timedelta(days=1)
    assert (opened, done["day"], done["signals"]) == (["s3://aref-dev-artifacts-1"], str(yesterday), 0)


def test_without_a_state_table_the_export_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(RuntimeError, match="STATE_TABLE"):
        feedback_export.handler({}, None)
