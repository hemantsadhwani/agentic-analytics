"""Sum the bottom level up the hierarchy: category × territory → category → total.

Forecasts are made only at the bottom (``"Bikes|Northwest"``). Every upper number is a plain
sum of bottom numbers, so the levels always add up: the Bikes forecast is exactly the sum of
the ten Bikes territories, and the total is exactly the sum of the four categories. This is
called "bottom-up" reconciliation; it is the simplest kind and the only one used here.
"""

from __future__ import annotations

import pandas as pd

from forecasting.contracts import LEVELS, SEP

BOTTOM = "category_territory"


def split_id(sid: str) -> tuple[str | None, str | None]:
    """``"Bikes|Northwest"`` → ``("Bikes", "Northwest")``; ``"Bikes"`` → ``("Bikes", None)``."""
    if sid == "total":
        return None, None
    category, _, territory = sid.partition(SEP)
    return category, territory or None


def _check_level(level: str) -> None:
    if level not in LEVELS:
        raise ValueError(f"unknown level {level!r}; expected one of {LEVELS}")


def _upper_ids(bottom_ids: pd.Series, level: str) -> pd.Series:
    """The parent id of each bottom id at ``level`` (``category`` or ``total``)."""
    if level == "total":
        return pd.Series("total", index=bottom_ids.index)
    return bottom_ids.str.split(SEP, regex=False).str[0]


def sum_panel(panel: pd.DataFrame, level: str) -> pd.DataFrame:
    """The bottom panel summed to ``level``. Same columns as the panel."""
    _check_level(level)
    if level == BOTTOM:
        return panel.copy()
    frame = panel.assign(series_id=_upper_ids(panel["series_id"], level))
    out = frame.groupby(["series_id", "period", "ds"], as_index=False)["units"].sum()
    out["category"] = out["series_id"].map(lambda s: split_id(s)[0])
    out["territory"] = None
    return out[list(panel.columns)].sort_values(["series_id", "ds"], ignore_index=True)


def at_level(frame: pd.DataFrame, level: str, keys: list[str],
             values: list[str]) -> pd.DataFrame:
    """Any bottom-level frame summed to ``level``.

    ``keys`` are the columns that stay (for example model, cutoff, period, step), ``values``
    the columns that are summed (for example yhat, actual, scale). Bottom: returned as is.
    """
    _check_level(level)
    if level == BOTTOM:
        return frame.copy()
    grouped = frame.assign(series_id=_upper_ids(frame["series_id"], level))
    return grouped.groupby(["series_id", *keys], as_index=False)[values].sum()

