"""One look of the watcher, as a run of the state machine: open the cases of a month, start each one.

It may run twice. A case is written once under its own id, and its first run has one name, so the second
time opens nothing and starts nothing.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from agentic_reporting.core.release_record import current_release
from agentic_reporting.workflows.tower import store
from agentic_reporting.workflows.tower.bench import Bench
from agentic_reporting.workflows.tower.records import Replay, open_case
from agentic_reporting.workflows.tower.sighting import Sighting
from agentic_reporting.workflows.tower.watch import closed_month, sightings
from forecasting.store import open_ro


def open_cases(bench: Bench, event: dict[str, Any]) -> dict[str, Any]:
    """Look at a month and carry what is wrong to a case each. ``event``: ``month`` (empty: the newest
    closed one), ``run`` (empty: a live look) and ``owner``."""
    replay = Replay(run=event["run"], owner=event["owner"]) if event["run"] else None
    now = datetime.now(UTC)             # one time for the whole look: the list then shows the biggest first
    cases = [open_case(sighting, trace_id=uuid.uuid4().hex, release=current_release(), opened_at=now,
                       replay=replay) for sighting in _seen(bench, event["month"])]
    for case in cases:
        store.open_once(bench.state, case)
        bench.runs.first(case)
    return {"go": "end", "cases": [case.id for case in cases]}


def _seen(bench: Bench, month: str) -> list[Sighting]:
    if bench.forecasts is None:
        return []
    forecasts = open_ro(bench.forecasts)
    try:
        return sightings(month or closed_month(forecasts), forecasts, bench.investigator.db)
    finally:
        forecasts.close()
