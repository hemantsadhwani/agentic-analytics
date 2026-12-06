"""Four baseline forecasts in plain numpy. Every model must beat these to be worth its cost.

Each baseline is a function with the one model signature of this package::

    fn(train: DataFrame[series_id, ds, units], horizon: int) -> DataFrame[series_id, ds, yhat]

* ``naive``           every future month = the last month.
* ``mean3``           every future month = the mean of the last 3 months.
* ``seasonal_naive``  each future month = the same month last year (``naive`` under 12 months).
* ``ses``             simple exponential smoothing: a weighted average where recent months
                      weigh more. The weight ``alpha`` (0.1 … 0.9) is the one with the lowest
                      in-sample one-step squared error. The forecast is flat.

Forecasts are clipped at 0: demand is never negative.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pandas as pd

from forecasting import config

ALPHAS = np.round(np.arange(0.1, 1.0, 0.1), 1)       # 0.1, 0.2, ..., 0.9


def future_months(last: pd.Timestamp, horizon: int) -> pd.DatetimeIndex:
    """The ``horizon`` month starts after ``last``."""
    return pd.date_range(last + pd.offsets.MonthBegin(1), periods=horizon, freq=config.FREQ)


def per_series(train: pd.DataFrame, horizon: int,
               rule: Callable[[np.ndarray, int], np.ndarray]) -> pd.DataFrame:
    """Apply ``rule(history, horizon) -> forecasts`` to each series; the model output frame."""
    parts = []
    for sid, rows in train.sort_values("ds").groupby("series_id", sort=True):
        yhat = np.clip(rule(rows["units"].to_numpy(dtype=float), horizon), 0, None)
        parts.append(pd.DataFrame({"series_id": sid, "ds": future_months(rows["ds"].max(), horizon),
                                   "yhat": yhat}))
    return pd.concat(parts, ignore_index=True)


def naive_rule(y: np.ndarray, horizon: int) -> np.ndarray:
    return np.repeat(y[-1], horizon)


def mean3_rule(y: np.ndarray, horizon: int) -> np.ndarray:
    return np.repeat(y[-3:].mean(), horizon)


def seasonal_naive_rule(y: np.ndarray, horizon: int) -> np.ndarray:
    """Target month h (1-based) is 12 months after index n − 12 + h − 1 of the history."""
    n, season = len(y), config.SEASON_LENGTH
    if n < season:
        return naive_rule(y, horizon)
    return np.array([y[n - season + (h % season)] for h in range(horizon)])


def ses_level(y: np.ndarray, alpha: float) -> tuple[float, float]:
    """Run smoothing over ``y``. Returns (final level, in-sample one-step squared error)."""
    level, sse = y[0], 0.0
    for value in y[1:]:
        sse += (value - level) ** 2          # the forecast for this month was the previous level
        level = alpha * value + (1 - alpha) * level
    return float(level), float(sse)


def ses_rule(y: np.ndarray, horizon: int) -> np.ndarray:
    fits = [ses_level(y, a) for a in ALPHAS]
    best = min(range(len(fits)), key=lambda i: fits[i][1])   # ties go to the smaller alpha
    return np.repeat(fits[best][0], horizon)


def naive(train: pd.DataFrame, horizon: int) -> pd.DataFrame:
    return per_series(train, horizon, naive_rule)


def mean3(train: pd.DataFrame, horizon: int) -> pd.DataFrame:
    return per_series(train, horizon, mean3_rule)


def seasonal_naive(train: pd.DataFrame, horizon: int) -> pd.DataFrame:
    return per_series(train, horizon, seasonal_naive_rule)


def ses(train: pd.DataFrame, horizon: int) -> pd.DataFrame:
    return per_series(train, horizon, ses_rule)
