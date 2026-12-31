"""The Quality page: scores per release, feedback by week, improvement notes, the planted faults.

* The scores are one file in the artifacts bucket. The release gate adds to it (``eval/release_gate.py``).
* The feedback counts come from the state table (``feedback.week_counts``).
* The notes and the planted faults are the improvement team's ``results.json``, which is in the package
  (``agents/improvement/note.py``). A note is written before its pull request exists, so the link is a search
  for the new test's id: the text of the pull request names it.

What has not been measured is empty or None, never 0.
"""

from __future__ import annotations

import json
import os

from agentic_reporting.agents.improvement.note import NotRun, ProofResult, read_results
from agentic_reporting.agents.improvement.records import Note
from agentic_reporting.core import feedback
from agentic_reporting.core.blobs import open_blobs
from agentic_reporting.core.kept import Kept
from agentic_reporting.core.quality_views import AgentScore, ImprovementNote, PlantedFaults, Quality

SCORE_HISTORY = "releases/score_history.json"
KEEP_SECONDS = 60.0
PULL_REQUESTS = "https://github.com/hemantsadhwani/sales-control-tower/pulls?q=is%3Apr+%22{test}%22"
# The agents that eval/datasets/improvement/faults.yaml plants nothing in; a test compares the two.
WITHOUT_PLANTED_FAULT = ["action", "improvement"]


def view() -> Quality:
    """Everything the Quality page shows."""
    return _VIEW()


def _build() -> Quality:
    results = read_results()
    return Quality(scores=_scores(), feedback=feedback.week_counts(), notes=_notes(results.notes),
                   planted_faults=_planted_faults(results.proof), without_planted_fault=WITHOUT_PLANTED_FAULT)


def _scores() -> list[AgentScore]:
    """What the release gate measured, newest release first; empty before its first run."""
    bucket = os.environ.get("ARTIFACTS_BUCKET")
    data = open_blobs(f"s3://{bucket}").get(SCORE_HISTORY) if bucket else None
    return [AgentScore.model_validate(row) for row in json.loads(data or "[]")]


def _notes(notes: list[Note]) -> list[ImprovementNote]:
    """The changes that were proposed. A dropped one opened no pull request."""
    return [_shown(note) for note in notes if note.outcome == "proposed"]


def _shown(note: Note) -> ImprovementNote:
    found, test, fix = note.diagnosis, note.test, note.fix
    return ImprovementNote(id=found.id, at=found.at, agent=found.group.agent, found=found.description,
                           file=found.file, failing_test=test.why if test else None,
                           fix=fix.why if fix else None,
                           pull_request=PULL_REQUESTS.format(test=test.case.id) if test else None)


def _planted_faults(proof: NotRun | ProofResult) -> PlantedFaults | None:
    if isinstance(proof, NotRun):
        return None
    return PlantedFaults(planted=proof.faults, found=proof.found, fixed=proof.fixed,
                         bad_fixes_let_through=proof.bad_fixes, ran_at=proof.at)


_VIEW = Kept(_build, KEEP_SECONDS)
