"""What the release gate reads and writes in the releases store (``s3://<dev's artifacts>/``).

    releases/<sha7>/release.json    read: what the deploy wrote about a release, with its release record
    releases/<sha7>/scores.json     written: every agent's score in that release, new or carried over
    releases/score_history.json     written: what was measured, newest first, for the Quality page
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict

from agentic_reporting.core.blobs import BlobStore
from agentic_reporting.core.quality import SCORE_HISTORY
from agentic_reporting.core.quality_views import AgentScore, Share

KEEP_IN_HISTORY = 100


class AgentResult(BaseModel):
    """One agent's last measurement. ``measured_in`` is an older release when the score was carried over."""
    model_config = ConfigDict(extra="forbid")
    score: Share
    pass_mark: Share
    questions: int
    wrong: dict[str, list[str]]
    measured_at: AwareDatetime
    measured_in: str


class Scores(BaseModel):
    """One release's ``scores.json``. ``compared_with``: the release that ran on prod at that moment, the one
    promoted last."""
    model_config = ConfigDict(extra="forbid")
    release: str
    compared_with: str | None
    gated_at: AwareDatetime
    passed: bool
    spent_usd: float
    agents: dict[str, AgentResult]


class Releases:
    """The releases in one store."""

    def __init__(self, blobs: BlobStore) -> None:
        self.blobs = blobs

    def release(self, name: str) -> dict[str, Any] | None:
        """``release.json`` of the release, or None."""
        data = self.blobs.get(_path(name, "release.json"))
        return json.loads(data) if data is not None else None

    def results(self, name: str) -> dict[str, AgentResult]:
        """Every agent's result in the release; empty when the gate never saw it."""
        data = self.blobs.get(_path(name, "scores.json"))
        return Scores.model_validate_json(data).agents if data is not None else {}

    def write(self, scores: Scores) -> None:
        """Keep the release's scores, and add what was measured now to the history."""
        self.blobs.put(_path(scores.release, "scores.json"), scores.model_dump_json(indent=1).encode("utf-8"),
                       "application/json")
        measured = [AgentScore(agent=agent, release=scores.release, score=result.score,
                               pass_mark=result.pass_mark, measured_at=result.measured_at)
                    for agent, result in sorted(scores.agents.items())
                    if result.measured_in == scores.release]
        again = {(row.agent, row.release) for row in measured}
        older = [row for row in self.history() if (row.agent, row.release) not in again]
        self.write_history([*measured, *older][:KEEP_IN_HISTORY])

    def history(self) -> list[AgentScore]:
        """What was measured, newest first."""
        return [AgentScore.model_validate(row) for row in json.loads(self.blobs.get(SCORE_HISTORY) or "[]")]

    def write_history(self, rows: list[AgentScore]) -> None:
        """Replace the history file."""
        text = json.dumps([row.model_dump(mode="json") for row in rows], indent=1)
        self.blobs.put(SCORE_HISTORY, text.encode("utf-8"), "application/json")


def _path(release: str, name: str) -> str:
    return f"releases/{release.removeprefix('release-')}/{name}"
