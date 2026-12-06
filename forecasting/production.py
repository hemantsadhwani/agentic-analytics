"""The production forecast: refit the champion on all the data, then build every level.

1. **Refit** the champion on the whole panel and forecast ``HORIZON`` months for every bottom
   series whose status is ``ok``. A ``too_short`` series gets ``mean3`` and is labelled
   ``model_name='fallback_mean3'`` so nobody mistakes it for the champion's work.
2. **Round first, then sum.** Each bottom p50 is rounded to whole units, and only then summed
   to category and total. So every level adds up exactly, with no rounding drift.
3. **Intervals per level** from that level's conformal percentiles and scale; p10 and p90 are
   rounded to whole units, never below 0, and p10 ≤ p50 ≤ p90.

The same "round, sum, add intervals" step also builds ``forecast_history``: the champion's
backtest forecasts on the evaluation origins, beside what happened.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from forecasting import baselines
from forecasting.backtest import check_model_output, month_text, series_scale
from forecasting.contracts import HORIZON, LEVELS
from forecasting.hierarchy import BOTTOM, at_level
from forecasting.intervals import add_intervals, fit_quantiles
from forecasting.models import ModelFn
from forecasting.scoring import level_frame, scored_rows

FALLBACK_NAME = "fallback_mean3"


def refit_bottom(panel: pd.DataFrame, catalog: pd.DataFrame, fn: ModelFn, name: str,
                 horizon: int = HORIZON) -> pd.DataFrame:
    """Bottom-level forecasts: ``series_id, ds, period, step, yhat, scale, model_name``."""
    train = panel[["series_id", "ds", "units"]]
    bottom = catalog[catalog["level"] == BOTTOM]
    ok_ids = pd.Index(bottom.loc[bottom["status"] == "ok", "series_id"])
    short = train[~train["series_id"].isin(ok_ids)]
    parts = []
    if len(ok_ids):
        out = fn(train[train["series_id"].isin(ok_ids)].copy(), horizon)
        check_model_output(out, ok_ids, panel["ds"].max(), horizon, name)
        parts.append(out.assign(model_name=name))
    if not short.empty:
        parts.append(baselines.mean3(short, horizon).assign(model_name=FALLBACK_NAME))
    frame = pd.concat(parts, ignore_index=True)
    last = panel["ds"].max().to_period("M")
    frame["step"] = [(d.to_period("M") - last).n for d in frame["ds"]]
    frame["period"] = frame["ds"].dt.strftime("%Y-%m")
    frame["scale"] = frame["series_id"].map(series_scale(train))
    return frame


def level_quantiles(champion_backtest: pd.DataFrame, origins: list[str]) -> dict[str, pd.DataFrame]:
    """Conformal percentiles per level from the champion's backtest at ``origins``."""
    out = {}
    for level in LEVELS:
        frame = level_frame(champion_backtest, level)
        out[level] = fit_quantiles(scored_rows(frame, level), origins)
    return out


def round_and_sum(bottom: pd.DataFrame, quantiles: dict[str, pd.DataFrame], keys: list[str],
                  values: list[str]) -> pd.DataFrame:
    """Round bottom yhat to whole units, sum to every level, add whole-unit intervals.

    ``keys`` stay as they are (for example period and step); ``values`` are summed besides
    ``p50`` and ``scale`` (for example ``actual``). Adds a ``level`` column."""
    rounded = bottom.assign(p50=np.round(bottom["yhat"].to_numpy(dtype=float)))
    columns = ["series_id", *keys, "p50", "scale", *values]
    parts = []
    for level in LEVELS:
        frame = at_level(rounded, level, keys, ["p50", "scale", *values])[columns]
        frame = add_intervals(frame, quantiles[level], p50_column="p50")
        frame["p10"] = np.minimum(np.round(frame["p10"]), frame["p50"])
        frame["p90"] = np.maximum(np.round(frame["p90"]), frame["p50"])
        parts.append(frame.assign(level=level))
    return pd.concat(parts, ignore_index=True)


def production_forecast(bottom: pd.DataFrame, quantiles: dict[str, pd.DataFrame],
                        champion: str) -> pd.DataFrame:
    """The ``forecasts`` table rows (all levels). Upper levels carry the champion's name."""
    frame = round_and_sum(bottom, quantiles, ["period", "step"], [])
    names = bottom.drop_duplicates("series_id").set_index("series_id")["model_name"]
    frame["model_name"] = frame["series_id"].map(names).fillna(champion)
    return frame[["series_id", "level", "period", "step", "p10", "p50", "p90", "model_name"]]


def forecast_history(champion_backtest: pd.DataFrame, quantiles: dict[str, pd.DataFrame],
                     evaluation: list[str]) -> pd.DataFrame:
    """The ``forecast_history`` rows: evaluation origins only, every level, beside the actual.
    ``quantiles`` must come from the calibration origins, so coverage here is out-of-sample."""
    rows = champion_backtest[champion_backtest["cutoff"].isin(evaluation)]
    frame = round_and_sum(rows, quantiles, ["cutoff", "period", "step"], ["actual"])
    return frame[["series_id", "level", "period", "step", "cutoff", "p10", "p50", "p90", "actual"]]


def trained_through(panel: pd.DataFrame) -> str:
    return month_text(panel["ds"].max())
