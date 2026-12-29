"""The Quality page: scores per release, feedback by week, improvement notes, the planted faults.

* The scores are one file in the artifacts bucket. The release gate adds to it (``eval/release_gate.py``).
* The feedback counts come from the state table (``feedback.week_counts``).
* The notes and the planted faults are the improvement team's ``results.json``, which is in the package.

What has not been measured is empty or None, never 0.
"""

from __future__ import annotations

import json
import os
from typing import Any

from agentic_reporting.core import feedback, prompts
from agentic_reporting.core.blobs import open_blobs
from agentic_reporting.core.kept import Kept
from agentic_reporting.core.quality_views import AgentScore, ImprovementNote, PlantedFaults, Quality

SCORE_HISTORY = "releases/score_history.json"
KEEP_SECONDS = 60.0
IMPROVEMENT = "improvement"
RESULTS = "results.json"
NOT_RUN = "not run yet"
PULL_REQUESTS = "https://github.com/hemantsadhwani/agentic-analytics/pulls"


def view() -> Quality:
    """Everything the Quality page shows."""
    return _VIEW()


def _build() -> Quality:
    results = _improvement_results()
    return Quality(scores=_scores(), feedback=feedback.week_counts(), notes=_notes(results["notes"]),
                   planted_faults=_planted_faults(results["proof"]))


def _scores() -> list[AgentScore]:
    """What the release gate measured, newest release first; empty before its first run."""
    bucket = os.environ.get("ARTIFACTS_BUCKET")
    data = open_blobs(f"s3://{bucket}").get(SCORE_HISTORY) if bucket else None
    return [AgentScore.model_validate(row) for row in json.loads(data or "[]")]


def _improvement_results() -> dict[str, Any]:
    path = prompts.agent_folder(IMPROVEMENT) / RESULTS
    if not path.is_file():
        return {"notes": [], "proof": {"state": NOT_RUN}}
    return json.loads(path.read_text(encoding="utf-8"))


def _notes(notes: list[dict[str, Any]]) -> list[ImprovementNote]:
    """The changes that were proposed. A dropped one opened no pull request."""
    proposed = [note["diagnosis"] for note in notes if note["outcome"] == "proposed"]
    return [ImprovementNote(id=found["id"], at=found["at"], agent=found["group"]["agent"],
                            summary=found["description"], pull_request=PULL_REQUESTS) for found in proposed]


def _planted_faults(proof: dict[str, Any]) -> PlantedFaults | None:
    if proof["state"] == NOT_RUN:
        return None
    return PlantedFaults(planted=proof["faults"], found=proof["found"], fixed=proof["fixed"],
                         bad_fixes_let_through=proof["bad_fixes"], ran_at=proof["at"])


_VIEW = Kept(_build, KEEP_SECONDS)
