"""The watcher: code that compares one closed month with its forecast. No model takes part.

    sightings("2013-06", store, db)     # the misses, the biggest first, after any source that stops early
    changed_months(store)               # ["2013-06", "2013-07", "2013-09"]: the months worth a replay

A miss is measured in units, not in percent. A small series misses by a large percent in most months,
and the largest change for the business would then drop out behind it.
"""

from __future__ import annotations

import calendar
import sqlite3
from datetime import date
from pathlib import Path
from typing import get_args

from agentic_reporting.agents.sales_chat.chat import knowledge, last_dates
from agentic_reporting.workflows.tower.sighting import DataGap, RangeMiss, Sighting
from forecasting.contracts import ForecastVsActualIn, Level
from forecasting.store import run_meta
from forecasting.tools import forecast_vs_actual

MOST_CASES = 5                          # a run opens at most so many cases
SALES_METRIC = "metric:total_units"     # what the forecasts are about; the graph names its date column


def sightings(month: str, store: sqlite3.Connection, db: str | Path) -> list[Sighting]:
    """What is wrong in ``month``, at most ``MOST_CASES``. ``store`` is the forecast store, open for
    reading, and ``db`` the sales database. A source that stops early comes first: it can explain the rest."""
    return [*_gaps(month, db), *_misses(month, store)][:MOST_CASES]


def closed_month(store: sqlite3.Connection) -> str:
    """The newest month with sales in the forecast store: what a live run looks at."""
    return str(run_meta(store)["as_of"])[:7]


def changed_months(store: sqlite3.Connection) -> list[str]:
    """The months with at least one miss, the oldest first. Only months that have a forecast made one
    month ahead can be here."""
    return sorted({miss.month for miss in _all_misses(store)})


def _misses(month: str, store: sqlite3.Connection) -> list[RangeMiss]:
    """The series outside their range in ``month``, the biggest miss first."""
    misses = [miss for miss in _all_misses(store) if miss.month == month]
    return sorted(misses, key=lambda miss: (-abs(miss.actual - miss.forecast), miss.series))


def _all_misses(store: sqlite3.Connection) -> list[RangeMiss]:
    """Every miss of every series. ``forecast_vs_actual`` leaves out a series with a short history."""
    misses = []
    for level in get_args(Level):
        found = forecast_vs_actual(store, ForecastVsActualIn(level=level))
        for values in found.rows:
            row = dict(zip(found.columns, values, strict=True))
            if row["inside_interval"] == "no":
                misses.append(RangeMiss(series=row["series_id"], month=row["period"],
                                        forecast=row["forecast_p50"], actual=row["actual"]))
    return misses


def _gaps(month: str, db: str | Path) -> list[DataGap]:
    """The sources whose data ends for good inside ``month``. A source is judged by the last date of all
    its data, as the investigation does: Reseller books orders on a month's last days only, so a month
    whose own orders end on the 29th is complete as long as a later month has orders."""
    year, number = map(int, month.split("-"))
    first_day, last_day = date(year, number, 1), date(year, number, calendar.monthrange(year, number)[1])
    graph, _ = knowledge(db)
    ends = last_dates(db, graph.nodes[SALES_METRIC]["time_column"], graph)
    return [DataGap(source=source, month=month, last_day=end)
            for source, end in sorted(ends.items()) if first_day <= end < last_day]
