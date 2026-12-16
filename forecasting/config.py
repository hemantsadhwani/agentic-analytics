"""Every fixed number of the forecasting pipeline, in one place, each with its reason.

Nothing here is tuned. AdventureWorks gives 35 months of history; with that little data, any
number picked by searching on the backtest would be scored on the same months that picked it.
So the numbers are fixed up front, written down, and copied into every run's ``config_json``.
"""

from __future__ import annotations

from typing import Any

from forecasting.contracts import HORIZON, LOWER_Q, MIN_HISTORY, UPPER_Q

# December 2010 holds only three days of orders (29-31 Dec). As a month it would look like a
# collapse in demand that never happened, so the panel starts with the first full month.
FIRST_MONTH = "2011-01"

FREQ = "MS"                      # pandas code for "month start": every month is dated YYYY-MM-01
SEASON_LENGTH = 12               # monthly data: the seasonal pattern repeats every 12 months
SCALE_MONTHS = 12                # an interval's width is scaled by the mean of the last 12 months
MIN_SCALE = 1.0                  # a scale is never below one unit, so a quiet series never divides by 0
SEED = 42

# Backtest: the first forecast origin comes after MIN_HISTORY months, then one month at a time.
FIRST_CUTOFF_AFTER = MIN_HISTORY
# Of the backtest origins, the first ones CALIBRATE the intervals and the rest EVALUATE them.
# 5 + 4 on this data: enough errors to estimate a 10th/90th percentile, and an untouched test.
CALIBRATION_ORIGINS = 5

# Interval quantiles: p10 and p90 make an 80% interval. Defined in ``forecasting.contracts``
# (LOWER_Q, UPPER_Q, imported above): the read side names the band's level from the same numbers.

# Promotion gate: the challenger must beat the best baseline on ALL of these, on the same origins
# (plus: its pinball loss must be no worse than the bar's; see gate.py).
GATE_MIN_WAPE_GAIN = 0.05        # at least 5% lower WAPE than the bar, relative
GATE_MAX_ABS_BIAS = 0.10         # forecast total within 10% of the actual total
GATE_COVERAGE_LOW = 0.70         # the 80% range must hold at least 70% of actuals (not over-confident)
# Above this the range is too cautious: less useful, but not misleading. A warning, never a block.
COVERAGE_WARN_HIGH = 0.90

# The global LightGBM model. Fixed, not tuned (see the module docstring).
LAGS = (1, 2, 3, 6, 12)
ROLLING_WINDOWS = (3, 6)         # rolling means over the last 3 and 6 months, on lag 1
LGBM_PARAMS: dict[str, Any] = {
    "n_estimators": 200,
    "learning_rate": 0.05,
    "num_leaves": 15,
    "min_child_samples": 5,      # LightGBM's min_data_in_leaf: small, the panel has few rows
    "seed": SEED,
    "deterministic": True,
    "num_threads": 1,
    "verbose": -1,
}


def as_dict() -> dict[str, Any]:
    """The run's configuration as plain JSON-ready values (stored with every run)."""
    return {
        "first_month": FIRST_MONTH, "freq": FREQ, "horizon": HORIZON, "min_history": MIN_HISTORY,
        "season_length": SEASON_LENGTH, "scale_months": SCALE_MONTHS, "min_scale": MIN_SCALE,
        "seed": SEED, "first_cutoff_after": FIRST_CUTOFF_AFTER,
        "calibration_origins": CALIBRATION_ORIGINS, "lower_q": LOWER_Q, "upper_q": UPPER_Q,
        "gate_min_wape_gain": GATE_MIN_WAPE_GAIN, "gate_max_abs_bias": GATE_MAX_ABS_BIAS,
        "gate_coverage_low": GATE_COVERAGE_LOW, "coverage_warn_high": COVERAGE_WARN_HIGH,
        "lags": list(LAGS), "rolling_windows": list(ROLLING_WINDOWS), "lgbm_params": LGBM_PARAMS,
    }
