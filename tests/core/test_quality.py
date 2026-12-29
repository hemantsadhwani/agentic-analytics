"""The Quality page: what was measured is shown, and what was not is empty, never nought."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from improvement_helpers import a_diagnosis

from agentic_reporting.agents.improvement.note import Results, pull_request_text
from agentic_reporting.agents.improvement.records import Edit, FailingTest, Fix, Note
from agentic_reporting.core import quality
from agentic_reporting.core.agent_manifest import all_manifests
from agentic_reporting.core.blobs import LocalBlobs
from eval.improvement_faults import load_faults

SCORE = {"agent": "report", "release": "release-abc1234", "score": 0.75, "pass_mark": 1.0,
         "measured_at": "2026-12-29T09:30:00Z"}
CASE = {"id": "found-d-0123456789ab", "agent": "investigation", "kind": "call", "system": "prompts/x.md",
        "input": "Units fell.", "checks": {"has_not": ["because"]}}


def a_note(outcome: str) -> Note:
    """One repaired diagnosis, as the workflow writes it."""
    found = a_diagnosis()
    test = FailingTest(diagnosis_id=found.id, case=CASE, why="The summary may not name a cause.",
                       fails_today=("it has: because",))
    fix = Fix(diagnosis_id=found.id, file=found.file, edits=[Edit(find="a", replace="b")],
              why="The rule now forbids a cause.")
    return Note(diagnosis=found, outcome=outcome, why="it passed the gate", test=test, fix=fix)


@pytest.fixture
def show(monkeypatch: pytest.MonkeyPatch) -> Callable[..., quality.Quality]:
    """The page for a result file of the improvement team."""
    def page(**results: Any) -> quality.Quality:
        quality._VIEW.forget()
        monkeypatch.setattr(quality, "read_results", lambda: Results(**results))
        return quality.view()
    return page


def test_before_anything_ran_the_page_is_empty(show: Any) -> None:
    page = show()
    assert (page.scores, page.feedback, page.notes, page.planted_faults) == ([], [], [], None)


def test_the_gates_scores_are_read_from_the_artifacts_bucket(
        show: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    blobs = LocalBlobs(tmp_path / "bucket")
    monkeypatch.setenv("ARTIFACTS_BUCKET", "aref-dev-artifacts-1")
    monkeypatch.setattr(quality, "open_blobs", {"s3://aref-dev-artifacts-1": blobs}.get)
    assert show().scores == []                               # the gate has not run: no file
    blobs.put(quality.SCORE_HISTORY, json.dumps([SCORE]).encode(), "application/json")
    quality._VIEW.forget()
    assert [(row.agent, row.score) for row in quality.view().scores] == [("report", 0.75)]


def test_a_proposed_change_shows_what_was_wrong_the_test_and_the_fix(show: Any) -> None:
    (note,) = show(notes=[a_note("proposed"), a_note("dropped")]).notes
    assert (note.agent, note.found, note.failing_test, note.fix) == (
        "investigation", "The second rule asks for a cause, and it should forbid one.",
        "The summary may not name a cause.", "The rule now forbids a cause.")
    assert note.pull_request.endswith("/pulls?q=is%3Apr+%22found-d-0123456789ab%22")
    assert "found-d-0123456789ab" in pull_request_text([a_note("proposed")])       # so the search finds it


def test_a_proof_that_ran_is_shown_also_when_it_failed(show: Any) -> None:
    proof = {"state": "failed", "at": "2026-12-29T01:00:00Z", "commit": "abc1234", "faults": 20, "found": 9,
             "fixed": 4, "bad_fixes": 1, "needed": {}, "spent_usd": 0.4}
    faults = show(proof=proof).planted_faults
    assert faults is not None
    assert (faults.planted, faults.found, faults.fixed, faults.bad_fixes_let_through) == (20, 9, 4, 1)


def test_the_page_names_every_agent_without_a_planted_fault(show: Any) -> None:
    planted = {fault.agent for fault in load_faults()}
    every_agent = {manifest.name for manifest in all_manifests()}
    assert show().without_planted_fault == sorted(every_agent - planted)


def test_the_file_of_the_release_can_be_read() -> None:
    quality._VIEW.forget()
    assert quality.view().without_planted_fault
