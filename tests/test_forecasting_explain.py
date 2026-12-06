"""Explanations: two facts that add up exactly to p50."""

from __future__ import annotations

import pandas as pd
import pytest

from forecasting.explain import CHANGE, DRIVERS, RECENT, explain, explain_one


def history(values: list[float], start: str = "2013-01") -> pd.Series:
    periods = pd.period_range(start, periods=len(values), freq="M").strftime("%Y-%m")
    return pd.Series(values, index=periods, dtype=float)


def test_two_drivers_by_hand():
    parts = dict(explain_one(history([100, 20, 21, 22]), 30.0))
    assert set(parts) == set(DRIVERS) == {RECENT, CHANGE}
    assert parts[RECENT] == pytest.approx(21.0)          # mean of 20, 21, 22
    assert parts[CHANGE] == pytest.approx(9.0)
    assert sum(parts.values()) == pytest.approx(30.0)


def test_a_rising_forecast_is_an_up_change():
    actuals = pd.DataFrame({"series_id": "total", "period": history([0.0] * 6).index,
                            "units": [10.0, 11.0, 12.0, 13.0, 14.0, 15.0]})
    forecasts = pd.DataFrame({"series_id": "total", "period": ["2013-07", "2013-08", "2013-09"],
                              "p50": [16.0, 14.0, 13.0]})
    out = explain(forecasts, actuals)
    assert len(out) == 6
    change = out[out["driver"] == CHANGE].set_index("period")
    assert change["direction"].to_dict() == {"2013-07": "up", "2013-08": "flat", "2013-09": "down"}
    sums = out.groupby("period")["contribution_units"].sum()
    assert sums.to_dict() == pytest.approx({"2013-07": 16.0, "2013-08": 14.0, "2013-09": 13.0})
    assert set(out.loc[out["driver"] == RECENT, "direction"]) == {"up"}


def test_the_sum_is_exact_when_the_level_has_decimals():
    parts = dict(explain_one(history([1.0, 2.0, 2.0]), 7.0))       # level 1.67 after rounding
    assert sum(parts.values()) == pytest.approx(7.0, abs=1e-9)
