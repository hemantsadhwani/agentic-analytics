"""The candidate models, all behind one signature, and the registry the backtest loops over.

    fn(train: DataFrame[series_id, ds, units], horizon: int) -> DataFrame[series_id, ds, yhat]

* Classical, one model per series (``statsforecast``, ``season_length=12``):
  ``auto_ets`` (exponential smoothing, form picked by AIC), ``auto_arima`` (ARIMA, orders
  picked by AIC), ``theta`` (the Theta method: a damped trend plus smoothing).
* Global, one model for all series (``mlforecast`` + LightGBM): ``lgbm_global`` learns from
  every series at once, using lags, rolling means and the month of year, with category and
  territory as categorical features. Each series is standardised first (its own mean and
  standard deviation), so big and small series share one model.

The heavy libraries are imported inside the functions, so the baselines alone (and their
tests) never pay for them.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pandas as pd

from forecasting import baselines, config
from forecasting.contracts import SEP

ModelFn = Callable[[pd.DataFrame, int], pd.DataFrame]


def _to_nixtla(train: pd.DataFrame) -> pd.DataFrame:
    """Rename to the Nixtla libraries' column names: unique_id, ds, y."""
    return train.rename(columns={"series_id": "unique_id", "units": "y"})[["unique_id", "ds", "y"]]


def _from_nixtla(out: pd.DataFrame, column: str) -> pd.DataFrame:
    frame = out.rename(columns={"unique_id": "series_id", column: "yhat"})
    frame["yhat"] = np.clip(frame["yhat"].to_numpy(dtype=float), 0, None)
    return frame[["series_id", "ds", "yhat"]].sort_values(["series_id", "ds"], ignore_index=True)


def _statsforecast(train: pd.DataFrame, horizon: int, model: object) -> pd.DataFrame:
    from statsforecast import StatsForecast

    sf = StatsForecast(models=[model], freq=config.FREQ, n_jobs=1)
    return _from_nixtla(sf.forecast(df=_to_nixtla(train), h=horizon), "m")


def auto_ets(train: pd.DataFrame, horizon: int) -> pd.DataFrame:
    from statsforecast.models import AutoETS

    return _statsforecast(train, horizon, AutoETS(season_length=config.SEASON_LENGTH, alias="m"))


def auto_arima(train: pd.DataFrame, horizon: int) -> pd.DataFrame:
    from statsforecast.models import AutoARIMA

    return _statsforecast(train, horizon, AutoARIMA(season_length=config.SEASON_LENGTH, alias="m"))


def theta(train: pd.DataFrame, horizon: int) -> pd.DataFrame:
    from statsforecast.models import Theta

    return _statsforecast(train, horizon, Theta(season_length=config.SEASON_LENGTH, alias="m"))


def _with_static_features(train: pd.DataFrame) -> pd.DataFrame:
    """Add category and territory (from the series id) as pandas categoricals."""
    frame = _to_nixtla(train)
    parts = frame["unique_id"].str.split(SEP, regex=False)
    frame["category"] = pd.Categorical(parts.str[0])
    frame["territory"] = pd.Categorical(parts.str[1])
    return frame


def lgbm_global(train: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """One LightGBM model for all series. Parameters are fixed in ``config.LGBM_PARAMS``.

    No tuning: with 35 months there is not enough data to tune the model and still test it
    honestly (every month used to pick parameters is a month that can no longer judge them).
    """
    import lightgbm as lgb
    from mlforecast import MLForecast
    from mlforecast.lag_transforms import RollingMean
    from mlforecast.target_transforms import LocalStandardScaler

    forecaster = MLForecast(
        models={"m": lgb.LGBMRegressor(**config.LGBM_PARAMS)},
        freq=config.FREQ,
        lags=list(config.LAGS),
        lag_transforms={1: [RollingMean(window_size=w) for w in config.ROLLING_WINDOWS]},
        date_features=["month"],
        target_transforms=[LocalStandardScaler()],   # each series on its own scale
        num_threads=1,
    )
    forecaster.fit(_with_static_features(train), static_features=["category", "territory"])
    return _from_nixtla(forecaster.predict(horizon), "m")


BASELINES: tuple[str, ...] = ("naive", "mean3", "seasonal_naive", "ses")

MODELS: dict[str, ModelFn] = {
    "naive": baselines.naive,
    "mean3": baselines.mean3,
    "seasonal_naive": baselines.seasonal_naive,
    "ses": baselines.ses,
    "auto_ets": auto_ets,
    "auto_arima": auto_arima,
    "theta": theta,
    "lgbm_global": lgbm_global,
}


def select(which: str) -> dict[str, ModelFn]:
    """``baselines`` → the four baselines; ``all`` → every model."""
    if which == "baselines":
        return {name: MODELS[name] for name in BASELINES}
    if which == "all":
        return dict(MODELS)
    raise ValueError(f"--models must be 'baselines' or 'all', not {which!r}")
