"""Explain each forecast with two facts that add up exactly to its p50.

For every series (every level) and every forecast month:

* ``recent level (average of the last 3 months)``  the mean of the series' last 3 actual
  months: "where demand is now".
* ``model's change from the recent level``  p50 minus that recent level: how far, and in which
  direction, the model moved away from where demand is now.

``direction`` is ``up``, ``down`` or ``flat`` by the sign of each contribution.

This works the same for every model, because it only uses the history and the forecast.
It DESCRIBES the forecast; it is not a cause, and it does not say what drove the model.

**Why there is no seasonal row.** Two seasonal estimates were tried on 2026-12-05: "the same
month last year minus the 3 months before it", and "the month against its calendar year's
average". Both read growth, or the January 2013 online launch, as a seasonal pattern. For the
total they gave +8,449 units for 2014-01 (the first) and +17,615 units for 2013-12 (the second).
With under three years of history the data cannot support a seasonal estimate, so the row was
removed rather than shown wrong.
"""

from __future__ import annotations

import pandas as pd

RECENT = "recent level (average of the last 3 months)"
CHANGE = "model's change from the recent level"
DRIVERS: tuple[str, ...] = (RECENT, CHANGE)
RECENT_MONTHS = 3


def recent_level(history: pd.Series) -> float:
    """Mean of the last 3 months of ``history`` (indexed by period, sorted)."""
    return float(history.tail(RECENT_MONTHS).mean())


def direction(value: float) -> str:
    return "up" if value > 0 else "down" if value < 0 else "flat"


def explain_one(history: pd.Series, p50: float) -> list[tuple[str, float]]:
    """The two (driver, contribution) pairs; they sum to ``p50`` (rounded to 0.01)."""
    recent = round(recent_level(history), 2)
    change = round(p50 - recent, 2)          # computed from the rounded level, so the sum is exact
    return [(RECENT, recent), (CHANGE, change)]


def explain(forecasts: pd.DataFrame, actuals: pd.DataFrame) -> pd.DataFrame:
    """Rows ``series_id, period, driver, contribution_units, direction`` for every forecast.

    ``forecasts`` has ``series_id, period, p50``; ``actuals`` has ``series_id, period, units``
    for every level, up to the last training month.
    """
    histories = {sid: rows.set_index("period")["units"].sort_index()
                 for sid, rows in actuals.groupby("series_id")}
    rows = []
    for sid, period, p50 in zip(forecasts["series_id"], forecasts["period"], forecasts["p50"],
                                strict=True):
        for driver, value in explain_one(histories[sid], float(p50)):
            rows.append({"series_id": sid, "period": period, "driver": driver,
                         "contribution_units": value, "direction": direction(value)})
    return pd.DataFrame(rows)
