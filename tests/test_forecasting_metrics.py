"""Each forecast metric against numbers worked out by hand."""

from __future__ import annotations

import math

import pytest

from forecasting import metrics

ACTUAL = [10.0, 20.0, 30.0]
FORECAST = [12.0, 18.0, 33.0]        # errors +2, -2, +3


def test_wape_is_sum_abs_error_over_sum_actual():
    assert metrics.wape(ACTUAL, FORECAST) == pytest.approx(7 / 60)


def test_bias_is_signed_and_positive_means_over_forecast():
    assert metrics.bias(ACTUAL, FORECAST) == pytest.approx(3 / 60)
    assert metrics.bias(ACTUAL, [5.0, 10.0, 15.0]) == pytest.approx(-0.5)


def test_wape_and_bias_are_nan_when_nothing_was_sold():
    assert math.isnan(metrics.wape([0, 0], [1, 1]))
    assert math.isnan(metrics.bias([0, 0], [1, 1]))


def test_naive_mae_is_mean_absolute_month_to_month_change():
    assert metrics.naive_mae([10, 12, 9, 9]) == pytest.approx((2 + 3 + 0) / 3)
    assert math.isnan(metrics.naive_mae([5]))


def test_mase_is_mean_over_series_and_skips_zero_scales():
    # series a: |errors| 2, 4 with scale 2 → (1 + 2) / 2 = 1.5
    # series b: |error| 3 with scale 1 → 3; series c has scale 0 → skipped
    actual = [10, 10, 10, 5]
    forecast = [12, 14, 13, 9]
    scale = [2, 2, 1, 0]
    series = ["a", "a", "b", "c"]
    assert metrics.mase(actual, forecast, scale, series) == pytest.approx((1.5 + 3) / 2)


def test_coverage_counts_actuals_inside_the_closed_interval():
    assert metrics.coverage([1, 5, 10, 11], [0, 5, 0, 0], [2, 9, 10, 10]) == pytest.approx(0.75)


def test_pinball_by_hand():
    # actual 10, p10 = 8 (under by 2): 0.1 * 2 = 0.2 ; p90 = 15 (over by 5): 0.1 * 5 = 0.5
    assert metrics.pinball_loss([10], [8], 0.1) == pytest.approx(0.2)
    assert metrics.pinball_loss([10], [15], 0.9) == pytest.approx(0.5)
    # actual 10, p10 = 12 (over by 2): 0.9 * 2 = 1.8 ; p90 = 7 (under by 3): 0.9 * 3 = 2.7
    assert metrics.pinball([10], [12], [7]) == pytest.approx((1.8 + 2.7) / 2)
    both = ((0.2 + 0.5) / 2 + (1.8 + 2.7) / 2) / 2      # the mean over the two rows
    assert metrics.pinball([10, 10], [8, 12], [15, 7]) == pytest.approx(both)


def test_skill_against_a_reference():
    assert metrics.skill(0.2, 0.25) == pytest.approx(0.2)
    assert metrics.skill(0.3, 0.25) == pytest.approx(-0.2)
    assert math.isnan(metrics.skill(0.2, 0.0))
