"""The library-backed models return the one output shape, never negative, deterministically."""

from __future__ import annotations

import forecasting_synth
import pandas as pd
import pytest

from forecasting import models


@pytest.fixture(scope="module")
def train() -> pd.DataFrame:
    return forecasting_synth.panel_frame(n_series=3, months=30)[["series_id", "ds", "units"]]


@pytest.mark.parametrize("name", ["auto_ets", "auto_arima", "theta", "lgbm_global"])
def test_model_output_shape(train, name):
    out = models.MODELS[name](train, 3)
    assert list(out.columns) == ["series_id", "ds", "yhat"]
    assert len(out) == 3 * 3 and (out["yhat"] >= 0).all()
    assert sorted(out["ds"].dt.strftime("%Y-%m").unique()) == ["2013-07", "2013-08", "2013-09"]


def test_lgbm_global_is_deterministic(train):
    pd.testing.assert_frame_equal(models.lgbm_global(train, 3), models.lgbm_global(train, 3))


def test_registry_and_selection():
    assert models.BASELINES == ("naive", "mean3", "seasonal_naive", "ses")
    assert set(models.select("baselines")) == set(models.BASELINES)
    assert len(models.select("all")) == 8
    with pytest.raises(ValueError):
        models.select("best")
