"""Keeping and counting feedback. The record itself is ``feedback_record.py`` (ADR-0056)."""

from __future__ import annotations

from agentic_reporting.core.feedback_record import Feedback, Signal, Subject
from agentic_reporting.core.quality_views import FeedbackKept, WeekCount


def record(signal: Feedback) -> None:
    """Keep one signal. The same id twice is kept once."""
    raise NotImplementedError("built by stream BE3")


def thumb(signal: Signal, subject: Subject, by: str) -> FeedbackKept:
    """Keep a thumb up or down from the page. ``by`` is ``u:<id>`` or ``visitor``. The agent, prompt and
    release come from our own record of the subject; ``refusals.NotFound`` when there is none."""
    raise NotImplementedError("built by stream BE3")


def week_counts() -> list[WeekCount]:
    """How often each signal was given in each week, newest week first."""
    raise NotImplementedError("built by stream BE3")
