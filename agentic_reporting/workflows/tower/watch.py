"""The watcher: code that compares one closed month with its forecast. No model takes part."""

from __future__ import annotations

import sqlite3

from agentic_reporting.workflows.tower.sighting import Sighting

MOST_CASES = 5                          # a run opens at most so many cases


def sightings(month: str, store: sqlite3.Connection) -> list[Sighting]:
    """What is wrong in ``month``: the misses, the biggest first, and the sources whose data stops
    early. At most ``MOST_CASES``. ``store`` is the forecast store, open for reading."""
    raise NotImplementedError("built by stream BE1")
