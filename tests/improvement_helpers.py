"""Records and models for the improvement team's tests: one diagnosis, and a model that follows a list."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentic_reporting.agents.improvement.records import Diagnosis
from agentic_reporting.core.feedback_record import Feedback
from agentic_reporting.core.providers import FakeProvider
from eval.improvement_faults import Fault, load_faults

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "samples" / "adventureworks.sqlite"
WRITER = "skills/investigate-a-change/prompts/writer.md"
GROUP: dict[str, Any] = {
    "id": "g-0123456789ab", "agent": "investigation", "signal": "check_failed", "reason": "cause_word",
    "prompt": {"name": "writer", "hash": "9f2c0a1b22cc"}, "count": 3, "trace_ids": ["trace-1"],
    "name": "summary states a cause"}
DIAGNOSIS: dict[str, Any] = {
    "id": "d-0123456789ab", "at": "2026-12-29T20:30:00Z", "release": "release-abc1234", "group": GROUP,
    "fault": "rule_wrong", "file": WRITER, "file_hash": "9f2c0a1b22cc",
    "description": "The second rule asks for a cause, and it should forbid one.",
    "model": "google.gemma-3-12b-it"}


def a_diagnosis(**changes: Any) -> Diagnosis:
    """A correct diagnosis with some fields changed."""
    return Diagnosis.model_validate({**DIAGNOSIS, **changes})


def a_failure(**changes: Any) -> Feedback:
    """One feedback record about a failed check of the investigation's writer."""
    fields = {"id": "f-1", "at": "2026-12-29T20:30:00Z", "signal": "check_failed", "reason": "cause_word",
              "subject": {"kind": "answer", "id": "a-1"}, "agent": "investigation", "trace_id": "trace-1",
              "release": "release-abc1234", "prompt": {"name": "writer", "hash": "9f2c0a1b22cc"},
              "by": "system:checker"}
    return Feedback.model_validate({**fields, **changes})


def says(*replies: Any) -> FakeProvider:
    """A model that gives these replies, one after the other."""
    return FakeProvider(list(replies))


def the_fault(name: str) -> Fault:
    """One planted fault of the proof, by its id."""
    return next(fault for fault in load_faults() if fault.id == name)
