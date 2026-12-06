"""Forecast error metrics, in plain numpy. Error = forecast − actual (positive = over-forecast).

* ``wape``     weighted absolute percentage error: sum |error| / sum actual. One number for a
               whole set of series, weighted by volume, and safe when some actuals are 0.
* ``bias``     sum error / sum actual. +0.08 means the forecasts were 8% too high in total.
* ``mase``     per series, the forecast's mean absolute error divided by the in-sample error
               of the one-step naive forecast ("next month = this month") on the same
               training data; then the mean over series. Under 1 beats that naive rule.
* ``coverage`` share of actuals inside [p10, p90]. An honest 80% interval gives about 0.8.
* ``pinball``  the mean pinball (quantile) loss of p10 and p90: lower is better.
* ``skill``    1 − WAPE(model) / WAPE(reference). +0.2 means 20% less error than the reference.

All return fractions (0.125 means 12.5%), and ``nan`` when they cannot be computed.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import ArrayLike

NAN = float("nan")


def _arrays(*values: ArrayLike) -> list[np.ndarray]:
    return [np.asarray(v, dtype=float) for v in values]


def wape(actual: ArrayLike, forecast: ArrayLike) -> float:
    y, f = _arrays(actual, forecast)
    total = y.sum()
    return float(np.abs(f - y).sum() / total) if total > 0 else NAN


def bias(actual: ArrayLike, forecast: ArrayLike) -> float:
    y, f = _arrays(actual, forecast)
    total = y.sum()
    return float((f - y).sum() / total) if total > 0 else NAN


def naive_mae(history: ArrayLike) -> float:
    """In-sample MAE of the one-step naive forecast: mean |y[t] − y[t−1]|. The MASE scale."""
    (y,) = _arrays(history)
    return float(np.abs(np.diff(y)).mean()) if len(y) > 1 else NAN


def mase(actual: ArrayLike, forecast: ArrayLike, scale: ArrayLike, series: ArrayLike) -> float:
    """Mean over series of (mean |error| / scale). ``scale`` is each row's ``naive_mae`` (the
    series' scale at that row's cutoff); rows whose scale is 0 or missing are skipped."""
    y, f, s = _arrays(actual, forecast, scale)
    groups = np.asarray(series)
    usable = np.isfinite(s) & (s > 0)
    scaled = np.abs(f - y)[usable] / s[usable]
    per_series = [scaled[groups[usable] == g].mean() for g in np.unique(groups[usable])]
    return float(np.mean(per_series)) if per_series else NAN


def coverage(actual: ArrayLike, lower: ArrayLike, upper: ArrayLike) -> float:
    y, lo, hi = _arrays(actual, lower, upper)
    return float(((y >= lo) & (y <= hi)).mean()) if len(y) else NAN


def pinball_loss(actual: ArrayLike, quantile_forecast: ArrayLike, q: float) -> float:
    """Mean quantile loss: under-forecasts cost ``q`` per unit, over-forecasts ``1 − q``."""
    y, f = _arrays(actual, quantile_forecast)
    diff = y - f
    return float(np.mean(np.maximum(q * diff, (q - 1) * diff))) if len(y) else NAN


def pinball(actual: ArrayLike, p10: ArrayLike, p90: ArrayLike) -> float:
    """Mean of the pinball losses at 0.1 (for p10) and 0.9 (for p90)."""
    return (pinball_loss(actual, p10, 0.1) + pinball_loss(actual, p90, 0.9)) / 2


def skill(model_wape: float, reference_wape: float) -> float:
    if not np.isfinite(reference_wape) or reference_wape <= 0:
        return NAN
    return float(1 - model_wape / reference_wape)
