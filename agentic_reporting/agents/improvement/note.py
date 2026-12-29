"""Step 7, in GitHub Actions: one note for each diagnosis, the text of the pull request, and the result file.

``results.json`` (in this folder, so the service can read it) is the one file the Quality screen reads:

    {"format": 1,
     "proof": {"state": "not run yet"},        # or the numbers of the planted-fault proof, see below
     "notes": [ {Note}, ... ]}                 # the newest first, at most 50

After the proof has run once, ``proof`` holds: ``state`` ("passed" or "failed"), ``at``, ``commit``,
``faults``, ``found``, ``fixed``, ``bad_fixes``, ``needed`` (the three marks) and ``spent_usd``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from agentic_reporting.agents.improvement.records import Note
from agentic_reporting.core import prompts

RESULTS = "agentic_reporting/agents/improvement/results.json"
KEEP_NOTES = 50


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NotRun(_Strict):
    """The proof has not run: nothing is claimed for the team."""

    state: Literal["not run yet"] = "not run yet"


class ProofResult(_Strict):
    """The numbers of the one real run of ``eval/improvement_proof.py``, whatever they show."""

    state: Literal["passed", "failed"]
    at: AwareDatetime
    commit: str
    faults: int
    found: int
    fixed: int
    bad_fixes: int
    needed: dict[str, int]
    spent_usd: float


class Results(_Strict):
    """Everything in ``results.json``."""

    format: Literal[1] = 1
    proof: NotRun | ProofResult = Field(default_factory=NotRun)
    notes: list[Note] = []


def read_results(root: Path = prompts.ROOT) -> Results:
    """The result file of the repo at ``root``."""
    return Results.model_validate_json((root / RESULTS).read_text(encoding="utf-8"))


def write_results(results: Results, root: Path = prompts.ROOT) -> None:
    """Write the result file, with line breaks, so that a pull request shows what changed."""
    text = json.dumps(results.model_dump(mode="json"), indent=1, ensure_ascii=False) + "\n"
    (root / RESULTS).write_text(text, encoding="utf-8", newline="\n")


def add_notes(notes: list[Note], root: Path = prompts.ROOT) -> None:
    """Put the notes of one run before the older ones."""
    results = read_results(root)
    write_results(results.model_copy(update={"notes": [*notes, *results.notes][:KEEP_NOTES]}), root)


def pull_request_text(notes: list[Note]) -> str:
    """What the person who approves reads first."""
    parts = ["The improvement team proposes these changes. It turned recorded failures into tests and fixes.",
             "Nothing here is merged by itself: read each change, then approve or close.",
             "To start the checks, close this pull request and open it again.", ""]
    return "\n".join([*parts, *[_section(note) for note in notes]])


def _section(note: Note) -> str:
    found = note.diagnosis
    lines = [f"## {found.group.name}", "",
             f"- Failures: {found.group.count} of `{found.group.agent}`, signal `{found.group.signal}`",
             f"- Diagnosis: {found.description}", f"- File: `{found.file}`",
             f"- Outcome: {note.outcome}. {note.why}"]
    if note.fix and note.test:
        lines += [f"- New test: `{note.test.case.id}`. {note.test.why}", f"- Change: {note.fix.why}"]
    return "\n".join([*lines, *_gate_lines(note), ""])


def _gate_lines(note: Note) -> list[str]:
    gate = note.gate
    if gate is None:
        return []
    known, hidden = gate.known, gate.hidden
    return [f"- Known cases that pass: {known.before} before, {known.after} now, of {known.cases}",
            f"- Hidden cases that pass: {hidden.before} before, {hidden.after} now, of {hidden.cases}",
            f"- Cost {gate.cost_change_pct:+.1f}%, time {gate.seconds_change_pct:+.1f}%"]
