"""Split-conformal intervals: ordering, clipping, and evaluation origins never calibrate."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from forecasting import config
from forecasting.intervals import add_intervals, fit_quantiles, interval, split_origins

CUTS = [f"2013-0{m}" for m in range(1, 10)]          # nine origins


def backtest_rows(seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rows = [{"cutoff": c, "step": s, "series_id": f"s{i}", "yhat": 100.0,
             "actual": 100.0 + rng.normal(0, 10), "scale": 50.0}
            for c in CUTS for s in (1, 2, 3) for i in range(10)]
    return pd.DataFrame(rows)


def test_split_uses_the_first_five_origins_to_calibrate():
    calibration, evaluation = split_origins(list(reversed(CUTS)))
    assert calibration == CUTS[:config.CALIBRATION_ORIGINS] and evaluation == CUTS[5:]
    with pytest.raises(ValueError):
        split_origins(CUTS[:5])


def test_quantiles_are_percentiles_of_scaled_errors_per_step():
    frame = backtest_rows()
    calibration, _ = split_origins(CUTS)
    q = fit_quantiles(frame, calibration).set_index("step")
    rows = frame[frame["cutoff"].isin(calibration) & (frame["step"] == 2)]
    r = (rows["actual"] - rows["yhat"]) / rows["scale"]
    assert q.loc[2, "q_low"] == pytest.approx(np.quantile(r, 0.1))
    assert q.loc[2, "q_high"] == pytest.approx(np.quantile(r, 0.9))
    assert q.loc[2, "errors"] == 50


def test_evaluation_origins_never_change_the_quantiles():
    frame = backtest_rows()
    calibration, evaluation = split_origins(CUTS)
    wild = frame.copy()
    wild.loc[wild["cutoff"].isin(evaluation), "actual"] = 1e9
    pd.testing.assert_frame_equal(fit_quantiles(frame, calibration), fit_quantiles(wild, calibration))
    assert not fit_quantiles(frame, CUTS).equals(fit_quantiles(wild, CUTS))   # it would, if used


def test_interval_is_ordered_and_clipped_at_zero():
    p10, p50, p90 = interval(np.array([10.0, 0.0, 50.0]), np.array([10.0, 10.0, 10.0]),
                             np.array([-3.0, -1.0, 0.5]), np.array([2.0, 1.0, -0.5]))
    assert p10.tolist() == [0.0, 0.0, 50.0]          # 10 − 30 clipped; a positive q_low pinned to p50
    assert p90.tolist() == [30.0, 10.0, 50.0]        # a negative q_high pinned to p50
    assert (p10 <= p50).all() and (p50 <= p90).all() and (p10 >= 0).all()


def test_add_intervals_maps_quantiles_by_step():
    q = pd.DataFrame({"step": [1, 2], "q_low": [-0.1, -0.2], "q_high": [0.1, 0.3]})
    frame = pd.DataFrame({"step": [1, 2], "yhat": [100.0, 100.0], "scale": [10.0, 10.0]})
    out = add_intervals(frame, q)
    assert out["p10"].tolist() == pytest.approx([99.0, 98.0])
    assert out["p90"].tolist() == pytest.approx([101.0, 103.0])
    with pytest.raises(ValueError, match="step"):
        add_intervals(frame.assign(step=[1, 3]), q)
