"""80% forecast intervals by split conformal prediction, in plain numpy.

The idea: look at how wrong the model was in the past, and widen today's forecast by that much.

1. For each backtest forecast take the **scaled error** r = (actual − yhat) / scale. Dividing
   by the series' scale (mean of its last 12 months) lets big and small series share one list.
2. Per level and per step (1, 2, 3 months ahead), take the 10th and 90th percentile of r over
   the CALIBRATION origins only (the first ``config.CALIBRATION_ORIGINS``).
3. The interval of a new forecast is p10 = yhat + q10·scale, p90 = yhat + q90·scale, clipped
   at 0 and ordered p10 ≤ p50 ≤ p90.

Coverage is measured on the EVALUATION origins (the rest), which the percentiles never saw;
so "80% of actuals fell inside" is an out-of-sample statement. The production forecast uses
percentiles from all origins (more errors, and nothing is left to evaluate there anyway).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from forecasting import config


def split_origins(cutoffs: list[str]) -> tuple[list[str], list[str]]:
    """(calibration origins, evaluation origins): the first ones calibrate, the rest evaluate."""
    ordered = sorted(set(cutoffs))
    n = config.CALIBRATION_ORIGINS
    if len(ordered) <= n:
        raise ValueError(f"need more than {n} backtest origins to calibrate and evaluate, got {len(ordered)}")
    return ordered[:n], ordered[n:]


def scaled_errors(frame: pd.DataFrame) -> np.ndarray:
    return ((frame["actual"] - frame["yhat"]) / frame["scale"]).to_numpy(dtype=float)


def fit_quantiles(frame: pd.DataFrame, origins: list[str]) -> pd.DataFrame:
    """Per step: the low and high percentile of scaled errors at ``origins``. Columns:
    ``step, q_low, q_high, errors`` (how many errors each pair rests on)."""
    rows = frame[frame["cutoff"].isin(origins)]
    if rows.empty:
        raise ValueError("no backtest rows at the calibration origins")
    out = []
    for step, part in rows.groupby("step"):
        r = scaled_errors(part)
        out.append({"step": int(step), "q_low": float(np.quantile(r, config.LOWER_Q)),
                    "q_high": float(np.quantile(r, config.UPPER_Q)), "errors": len(r)})
    return pd.DataFrame(out)


def interval(p50: np.ndarray, scale: np.ndarray, q_low: np.ndarray,
             q_high: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(p10, p50, p90): shifted by the scaled percentiles, clipped at 0, ordered."""
    p50 = np.clip(p50, 0, None)
    p10 = np.minimum(np.clip(p50 + q_low * scale, 0, None), p50)
    p90 = np.maximum(p50 + q_high * scale, p50)
    return p10, p50, p90


def add_intervals(frame: pd.DataFrame, quantiles: pd.DataFrame,
                  p50_column: str = "yhat") -> pd.DataFrame:
    """``frame`` (with ``step`` and ``scale``) plus ``p10, p50, p90`` columns."""
    q = quantiles.set_index("step")
    missing = set(frame["step"]) - set(q.index)
    if missing:
        raise ValueError(f"no interval quantiles for step(s) {sorted(missing)}")
    p10, p50, p90 = interval(frame[p50_column].to_numpy(dtype=float),
                             frame["scale"].to_numpy(dtype=float),
                             frame["step"].map(q["q_low"]).to_numpy(dtype=float),
                             frame["step"].map(q["q_high"]).to_numpy(dtype=float))
    return frame.assign(p10=p10, p50=p50, p90=p90)
