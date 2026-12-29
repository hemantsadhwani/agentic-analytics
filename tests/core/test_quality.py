"""The Quality page: what was measured is shown, and what was not is empty, never nought."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentic_reporting.core import prompts, quality
from agentic_reporting.core.blobs import LocalBlobs

SCORE = {"agent": "report", "release": "release-abc1234", "score": 0.75, "pass_mark": 1.0,
         "measured_at": "2026-12-29T09:30:00Z"}
GROUP = {"id": "g-0123456789ab", "agent": "sales_chat", "signal": "correction", "count": 3, "name": "margins"}


def a_note(number: int, outcome: str) -> dict[str, Any]:
    return {"outcome": outcome, "why": "w", "diagnosis": {
        "id": f"d-{number}", "at": "2026-12-29T01:00:00Z", "group": GROUP,
        "description": "The rule is missing."}}


@pytest.fixture
def results(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Where the improvement team's file is read from; it is not there yet."""
    quality._VIEW.forget()
    monkeypatch.setattr(prompts, "agent_folder", lambda agent: tmp_path / agent)
    (tmp_path / "improvement").mkdir()
    return tmp_path / "improvement" / "results.json"


def test_before_anything_ran_the_page_is_empty(results: Path) -> None:
    page = quality.view()
    assert (page.scores, page.feedback, page.notes, page.planted_faults) == ([], [], [], None)


def test_the_gates_scores_are_read_from_the_artifacts_bucket(
        results: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    blobs = LocalBlobs(tmp_path / "bucket")
    monkeypatch.setenv("ARTIFACTS_BUCKET", "aref-dev-artifacts-1")
    monkeypatch.setattr(quality, "open_blobs", {"s3://aref-dev-artifacts-1": blobs}.get)
    assert quality.view().scores == []                       # the gate has not run: no file
    blobs.put(quality.SCORE_HISTORY, json.dumps([SCORE]).encode(), "application/json")
    quality._VIEW.forget()
    assert [(row.agent, row.score) for row in quality.view().scores] == [("report", 0.75)]


def test_only_proposed_changes_are_notes_and_an_unrun_proof_is_none(results: Path) -> None:
    results.write_text(json.dumps({"format": 1, "proof": {"state": "not run yet"},
                                   "notes": [a_note(1, "proposed"), a_note(2, "dropped")]}), encoding="utf-8")
    page = quality.view()
    assert [(note.id, note.agent, note.summary) for note in page.notes] == [
        ("d-1", "sales_chat", "The rule is missing.")]
    assert page.planted_faults is None


def test_a_proof_that_ran_is_shown_also_when_it_failed(results: Path) -> None:
    proof = {"state": "failed", "at": "2026-12-29T01:00:00Z", "commit": "abc1234", "faults": 20, "found": 9,
             "fixed": 4, "bad_fixes": 1, "needed": {}, "spent_usd": 0.4}
    results.write_text(json.dumps({"format": 1, "proof": proof, "notes": []}), encoding="utf-8")
    faults = quality.view().planted_faults
    assert faults is not None
    assert (faults.planted, faults.found, faults.fixed, faults.bad_fixes_let_through) == (20, 9, 4, 1)
