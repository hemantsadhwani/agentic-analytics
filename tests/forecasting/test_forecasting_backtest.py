"""Rolling-origin backtest: the cutoffs, the fallback, the hierarchy, and NO LEAKAGE."""

from __future__ import annotations

import forecasting_synth
import pandas as pd
import pytest

from forecasting import baselines, models
from forecasting.backtest import cutoffs, forecast_at_cutoff, month_text, run_backtest
from forecasting.hierarchy import at_level, sum_panel


@pytest.fixture(scope="module")
def panel() -> pd.DataFrame:
    return forecasting_synth.panel_frame(n_series=3, months=35)


def test_cutoffs_start_after_24_months_and_leave_three_target_months(panel):
    cuts = [month_text(c) for c in cutoffs(panel)]
    assert cuts[0] == "2012-12" and cuts[-1] == "2013-08" and len(cuts) == 9


def test_backtest_rows_steps_and_actuals(panel):
    bt = run_backtest(panel, {"naive": baselines.naive})
    assert len(bt) == 9 * 3 * 3                     # cutoffs × series × steps
    assert set(bt["step"]) == {1, 2, 3}
    row = bt[(bt["cutoff"] == "2012-12") & (bt["step"] == 2) & (bt["series_id"] == "Bikes|T0")]
    truth = panel[(panel["series_id"] == "Bikes|T0") & (panel["period"] == "2013-02")]["units"]
    assert row["period"].item() == "2013-02" and row["actual"].item() == truth.item()


def test_a_short_series_gets_mean3_and_is_marked_fallback(panel):
    late = panel[panel["series_id"] == "Bikes|T2"].iloc[20:]       # starts 20 months later
    mixed = pd.concat([panel[panel["series_id"] != "Bikes|T2"], late], ignore_index=True)
    out = forecast_at_cutoff(mixed, pd.Timestamp("2012-12-01"), "naive", baselines.naive)
    methods = out.groupby("series_id")["method"].first().to_dict()
    assert methods == {"Bikes|T0": "model", "Clothing|T1": "model", "Bikes|T2": "fallback"}
    expected = late[late["ds"] <= "2012-12-01"]["units"].tail(3).mean()
    assert out[out["series_id"] == "Bikes|T2"]["yhat"].tolist() == pytest.approx([expected] * 3)


def test_scale_is_the_mean_of_the_last_twelve_training_months(panel):
    out = forecast_at_cutoff(panel, pd.Timestamp("2012-12-01"), "naive", baselines.naive)
    train = panel[(panel["series_id"] == "Bikes|T0") & (panel["ds"] <= "2012-12-01")]
    assert out[out["series_id"] == "Bikes|T0"]["scale"].iloc[0] == pytest.approx(
        train["units"].tail(12).mean())


# ------------------------------------------------------------------ leakage
CUT = pd.Timestamp("2013-02-01")


def _future_changed(panel: pd.DataFrame) -> pd.DataFrame:
    """The same panel with every row after the cutoff replaced by a huge number."""
    return panel.assign(units=panel["units"].where(panel["ds"] <= CUT, 99_999.0))


def leaky_model(full_panel: pd.DataFrame) -> models.ModelFn:
    """Deliberately wrong: it peeks at the full panel instead of its training rows."""
    def fn(train: pd.DataFrame, horizon: int) -> pd.DataFrame:
        out = baselines.naive(train, horizon)
        return out.assign(yhat=full_panel["units"].mean())
    return fn


@pytest.mark.parametrize("name", sorted(models.MODELS))
def test_no_model_sees_rows_after_the_cutoff(panel, name):
    fn = models.MODELS[name]
    before = forecast_at_cutoff(panel, CUT, name, fn)
    after = forecast_at_cutoff(_future_changed(panel), CUT, name, fn)
    pd.testing.assert_frame_equal(before, after)


def test_the_leakage_test_can_fail(panel):
    """Proof the test above has teeth: a model that peeks gives different forecasts."""
    before = forecast_at_cutoff(panel, CUT, "leaky", leaky_model(panel))
    changed = _future_changed(panel)
    after = forecast_at_cutoff(changed, CUT, "leaky", leaky_model(changed))
    with pytest.raises(AssertionError):
        pd.testing.assert_frame_equal(before, after)


# ------------------------------------------------------------------ hierarchy
def test_upper_levels_are_exact_sums_of_the_bottom(panel):
    bt = run_backtest(panel, {"mean3": baselines.mean3})
    keys, values = ["model_name", "cutoff", "period", "step"], ["yhat", "actual", "scale"]
    category = at_level(bt, "category", keys, values)
    total = at_level(bt, "total", keys, values)
    assert set(category["series_id"]) == {"Bikes", "Clothing"}
    for col in values:
        assert total[col].sum() == pytest.approx(bt[col].sum())
        assert category[col].sum() == pytest.approx(bt[col].sum())
    one = category[(category["series_id"] == "Bikes") & (category["cutoff"] == "2013-01")
                   & (category["step"] == 1)]["yhat"].item()
    parts = bt[bt["series_id"].str.startswith("Bikes|") & (bt["cutoff"] == "2013-01")
               & (bt["step"] == 1)]["yhat"].sum()
    assert one == pytest.approx(parts)


def test_sum_panel_adds_up_per_month(panel):
    total = sum_panel(panel, "total")
    assert len(total) == 35 and total["units"].sum() == pytest.approx(panel["units"].sum())
