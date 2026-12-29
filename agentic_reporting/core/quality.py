"""The Quality page: scores per release, feedback by week, improvement notes, the planted faults."""

from __future__ import annotations

from agentic_reporting.core.quality_views import Quality


def view() -> Quality:
    """Everything the Quality page shows."""
    raise NotImplementedError("built by stream BE3")
