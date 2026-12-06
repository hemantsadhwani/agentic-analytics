"""Rolling-origin backtest: forecast the past as if it were the future, then compare.

Pick a month, the **cutoff**. Hide everything after it. Train on what is left, forecast the
next ``HORIZON`` months, and compare with what really happened. Then move the cutoff one month
later and repeat (an "expanding window": each origin sees all earlier months).

* The first cutoff comes after ``MIN_HISTORY`` (24) months of panel; the last is the latest
  cutoff whose ``HORIZON`` target months all have actuals. Both come from the panel.
* **No leakage.** A model function receives ONLY rows with ``ds <= cutoff``. The interval
  scale and the history length are also computed from those rows only.
* A series with under ``MIN_HISTORY`` months at a cutoff is forecast by ``mean3`` and marked
  ``method='fallback'``. It is needed so the upper levels are complete, but it is left out of
  the bottom-level scores. A series that has not started yet at the cutoff is forecast as 0.

Output, one long frame (one row per model, series, cutoff and target month)::

    model_name, series_id, cutoff, period, step (1..3), yhat, actual, method, scale

``scale`` is the mean of the series' last 12 training months (at least 1.0); the intervals
use it so that big and small series can share one error distribution.
"""

from __future__ import annotations

import pandas as pd

from forecasting import baselines, config
from forecasting.contracts import HORIZON, MIN_HISTORY
from forecasting.models import ModelFn

BACKTEST_COLUMNS = ["model_name", "series_id", "cutoff", "period", "step", "yhat", "actual",
                    "method", "scale"]


def month_text(ts: pd.Timestamp) -> str:
    return ts.strftime("%Y-%m")


def cutoffs(panel: pd.DataFrame, horizon: int = HORIZON,
            first_after: int = config.FIRST_CUTOFF_AFTER) -> list[pd.Timestamp]:
    """Every origin: from month ``first_after`` of the panel to ``horizon`` months before its end."""
    first = panel["ds"].min() + pd.DateOffset(months=first_after - 1)
    last = panel["ds"].max() - pd.DateOffset(months=horizon)
    return list(pd.date_range(first, last, freq=config.FREQ))


def series_scale(train: pd.DataFrame) -> pd.Series:
    """Per series: mean of its last ``SCALE_MONTHS`` training months, never below ``MIN_SCALE``."""
    recent = train.sort_values("ds").groupby("series_id")["units"].apply(
        lambda u: u.tail(config.SCALE_MONTHS).mean())
    return recent.clip(lower=config.MIN_SCALE)


def check_model_output(out: pd.DataFrame, ids: pd.Index, cutoff: pd.Timestamp, horizon: int,
                       name: str) -> None:
    """A model must return exactly ``horizon`` months after the cutoff for every series it got."""
    expected = set(baselines.future_months(cutoff, horizon))
    for sid in ids:
        got = set(out.loc[out["series_id"] == sid, "ds"])
        if got != expected:
            raise RuntimeError(f"{name} returned months {sorted(got)} for {sid} at {month_text(cutoff)}")


def forecast_at_cutoff(panel: pd.DataFrame, cutoff: pd.Timestamp, name: str, fn: ModelFn,
                       horizon: int = HORIZON) -> pd.DataFrame:
    """Every series' forecast for the ``horizon`` months after ``cutoff`` (no actuals yet)."""
    train = panel.loc[panel["ds"] <= cutoff, ["series_id", "ds", "units"]]
    months = train.groupby("series_id").size()
    long_ids, short_ids = months[months >= MIN_HISTORY].index, months[months < MIN_HISTORY].index
    parts = []
    if len(long_ids):
        out = fn(train[train["series_id"].isin(long_ids)].copy(), horizon)
        check_model_output(out, long_ids, cutoff, horizon, name)
        parts.append(out.assign(method="model"))
    if len(short_ids):
        parts.append(baselines.mean3(train[train["series_id"].isin(short_ids)], horizon)
                     .assign(method="fallback"))
    not_started = sorted(set(panel["series_id"]) - set(months.index))
    for sid in not_started:          # no history at all: the honest forecast is 0
        parts.append(pd.DataFrame({"series_id": sid, "ds": baselines.future_months(cutoff, horizon),
                                   "yhat": 0.0, "method": "fallback"}))
    frame = pd.concat(parts, ignore_index=True)
    frame["scale"] = frame["series_id"].map(series_scale(train)).fillna(config.MIN_SCALE)
    frame["step"] = (frame["ds"].dt.to_period("M") - cutoff.to_period("M")).map(lambda d: d.n)
    return frame.assign(model_name=name, cutoff=month_text(cutoff))


def add_actuals(frame: pd.DataFrame, panel: pd.DataFrame) -> pd.DataFrame:
    """Join what happened. A month before a series' first sale counts as 0 units."""
    actual = panel.set_index(["series_id", "ds"])["units"]
    keys = pd.MultiIndex.from_arrays([frame["series_id"], frame["ds"]])
    out = frame.assign(actual=actual.reindex(keys).fillna(0.0).to_numpy())
    out["period"] = out["ds"].dt.strftime("%Y-%m")
    return out


def run_backtest(panel: pd.DataFrame, models: dict[str, ModelFn],
                 horizon: int = HORIZON) -> pd.DataFrame:
    """Every model at every cutoff, as one long frame with ``BACKTEST_COLUMNS``."""
    parts = [forecast_at_cutoff(panel, cut, name, fn, horizon)
             for name, fn in models.items() for cut in cutoffs(panel, horizon)]
    frame = add_actuals(pd.concat(parts, ignore_index=True), panel)
    return frame[BACKTEST_COLUMNS].sort_values(
        ["model_name", "cutoff", "series_id", "step"], ignore_index=True)
