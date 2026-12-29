"""The four baselines on tiny hand-made series."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from forecasting import baselines


def frame(values: list[float], sid: str = "Bikes|North", start: str = "2012-01-01") -> pd.DataFrame:
    ds = pd.date_range(start, periods=len(values), freq="MS")
    return pd.DataFrame({"series_id": sid, "ds": ds, "units": np.asarray(values, dtype=float)})


def test_naive_repeats_the_last_month_with_the_next_month_dates():
    out = baselines.naive(frame([3, 4, 7]), 3)
    assert out["yhat"].tolist() == [7, 7, 7]
    assert out["ds"].dt.strftime("%Y-%m").tolist() == ["2012-04", "2012-05", "2012-06"]
    assert list(out.columns) == ["series_id", "ds", "yhat"]


def test_mean3_is_the_mean_of_the_last_three_months():
    assert baselines.mean3(frame([100, 3, 6, 9]), 2)["yhat"].tolist() == [6, 6]


def test_seasonal_naive_uses_the_same_month_last_year():
    values = list(range(1, 16))                   # Jan 2012 = 1 ... Mar 2013 = 15
    out = baselines.seasonal_naive(frame(values), 3)
    # next months are Apr, May, Jun 2013 → Apr, May, Jun 2012 = 4, 5, 6
    assert out["yhat"].tolist() == [4, 5, 6]


def test_seasonal_naive_falls_back_to_naive_under_twelve_months():
    assert baselines.seasonal_naive(frame([1, 2, 5]), 3)["yhat"].tolist() == [5, 5, 5]


def test_ses_on_a_flat_series_returns_the_level():
    assert baselines.ses(frame([5, 5, 5, 5]), 3)["yhat"].tolist() == pytest.approx([5, 5, 5])


def test_ses_picks_the_alpha_with_the_lowest_one_step_error():
    y = np.array([10.0, 20.0, 10.0, 20.0, 10.0])
    errors = {a: baselines.ses_level(y, a)[1] for a in baselines.ALPHAS}
    best = min(errors, key=errors.get)
    level, _ = baselines.ses_level(y, best)
    assert baselines.ses_rule(y, 2).tolist() == pytest.approx([level, level])
    # by hand for alpha 0.5: levels 10 → 15 → 12.5 → 16.25 → 13.125
    assert baselines.ses_level(y, 0.5)[0] == pytest.approx(13.125)


def test_each_series_is_forecast_separately():
    train = pd.concat([frame([1, 1, 1], "A|x"), frame([9, 9, 9], "B|y")], ignore_index=True)
    out = baselines.naive(train, 2)
    assert out.groupby("series_id")["yhat"].first().to_dict() == {"A|x": 1, "B|y": 9}


def test_forecasts_are_never_negative():
    out = baselines.per_series(frame([1, 2, 3]), 2, lambda y, h: np.array([-5.0, 2.0]))
    assert out["yhat"].tolist() == [0, 2]
