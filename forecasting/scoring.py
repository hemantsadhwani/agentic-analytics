"""Score the backtest: one row of metrics per model and level.

For each model and each level (total, category, category × territory), all steps pooled:

* ``series``, ``origins``  how many series and forecast origins were scored;
* ``wape``, ``bias``, ``mase``  over ALL origins;
* ``coverage_80``, ``pinball``  over the EVALUATION origins only, with intervals whose
  percentiles came from the calibration origins (see ``intervals.py``);
* ``skill_vs_baseline``  1 − WAPE / WAPE of the best baseline at that level.

At the bottom level only ``method='model'`` rows are scored: fallback rows (series too short
at that cutoff) are not the model's work. Upper levels sum every bottom row, fallback included,
because that is what a reader of the category or total forecast would get.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from forecasting import metrics
from forecasting.contracts import LEVELS
from forecasting.hierarchy import BOTTOM, at_level, sum_panel
from forecasting.intervals import add_intervals, fit_quantiles, split_origins

KEYS = ["model_name", "cutoff", "period", "step"]
VALUES = ["yhat", "actual", "scale"]


def level_frame(backtest: pd.DataFrame, level: str) -> pd.DataFrame:
    """The backtest at ``level``; at the bottom, every row (fallback included)."""
    return at_level(backtest, level, KEYS, VALUES)


def scored_rows(frame: pd.DataFrame, level: str) -> pd.DataFrame:
    """The rows that count for a score: at the bottom, the model's own rows only."""
    return frame[frame["method"] == "model"] if level == BOTTOM else frame


def naive_scales(panel: pd.DataFrame, level: str, cutoffs: list[str]) -> pd.DataFrame:
    """MASE scale per series and cutoff, from that cutoff's training months only."""
    frame = sum_panel(panel, level)
    rows = []
    for cut in cutoffs:
        train = frame[frame["period"] <= cut]
        for sid, part in train.groupby("series_id"):
            rows.append({"series_id": sid, "cutoff": cut,
                         "naive_mae": metrics.naive_mae(part["units"].to_numpy())})
    return pd.DataFrame(rows)


def score(rows: pd.DataFrame, scales: pd.DataFrame, calibration: list[str],
          evaluation: list[str]) -> dict[str, float]:
    """The metrics of one model at one level (``rows`` already filtered to scored rows)."""
    with_scale = rows.merge(scales, on=["series_id", "cutoff"], how="left")
    held_out = add_intervals(rows[rows["cutoff"].isin(evaluation)],
                             fit_quantiles(rows, calibration))
    return {
        "series": int(rows["series_id"].nunique()),
        "origins": int(rows["cutoff"].nunique()),
        "wape": metrics.wape(rows["actual"], rows["yhat"]),
        "mase": metrics.mase(with_scale["actual"], with_scale["yhat"], with_scale["naive_mae"],
                             with_scale["series_id"]),
        "bias": metrics.bias(rows["actual"], rows["yhat"]),
        "coverage_80": metrics.coverage(held_out["actual"], held_out["p10"], held_out["p90"]),
        "pinball": metrics.pinball(held_out["actual"], held_out["p10"], held_out["p90"]),
    }


def add_skill(table: pd.DataFrame, baselines: tuple[str, ...]) -> pd.DataFrame:
    """``skill_vs_baseline`` against the best baseline (lowest WAPE) at each level."""
    skills = []
    for _, row in table.iterrows():
        same_level = table[(table["level"] == row["level"]) & table["model_name"].isin(baselines)]
        best = same_level["wape"].min() if len(same_level) else np.nan
        skills.append(metrics.skill(row["wape"], best))
    return table.assign(skill_vs_baseline=skills)


def metrics_table(backtest: pd.DataFrame, panel: pd.DataFrame,
                  baselines: tuple[str, ...]) -> pd.DataFrame:
    """One row per model × level with every metric (see the module docstring)."""
    all_cutoffs = sorted(backtest["cutoff"].unique())
    calibration, evaluation = split_origins(all_cutoffs)
    rows = []
    for level in LEVELS:
        frame, scales = level_frame(backtest, level), naive_scales(panel, level, all_cutoffs)
        for name, part in frame.groupby("model_name", sort=True):
            rows.append({"model_name": name, "level": level,
                         **score(scored_rows(part, level), scales, calibration, evaluation)})
    return add_skill(pd.DataFrame(rows), baselines)
