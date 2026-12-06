"""The promotion gate: promote, refuse for each of the four reasons, and the warnings."""

from __future__ import annotations

import pandas as pd

from forecasting.gate import decide

BASELINES = ("naive", "mean3", "seasonal_naive", "ses")
HEALTHY = {"bias": 0.0, "coverage_80": 0.8, "pinball": 30.0}


def table(challenger: dict, bar: dict | None = None) -> pd.DataFrame:
    rows = [
        {"model_name": "naive", "level": "category_territory", "wape": 0.40, **HEALTHY},
        {"model_name": "ses", "level": "category_territory", "wape": 0.30, **HEALTHY, **(bar or {})},
        {"model_name": "theta", "level": "category_territory", "wape": 0.35, **HEALTHY},
        {"model_name": "lgbm_global", "level": "category_territory", **challenger},
        {"model_name": "lgbm_global", "level": "total", "wape": 0.01, **HEALTHY},
    ]
    return pd.DataFrame(rows)


GOOD = {"wape": 0.25, "bias": 0.03, "coverage_80": 0.82, "pinball": 25.0}


def failed(decision) -> list[str]:
    return [r for r in decision.reasons if r.startswith("FAIL")]


def test_a_better_challenger_is_promoted_with_four_passing_rules():
    d = decide(table(GOOD), BASELINES)
    assert (d.champion, d.challenger, d.promoted) == ("lgbm_global", "lgbm_global", True)
    assert sum(r.startswith("PASS") for r in d.reasons) == 4
    assert any("ses" in r and "30.0%" in r for r in d.reasons)
    assert d.warnings == []


def test_refused_when_the_wape_gain_is_under_five_percent():
    d = decide(table({**GOOD, "wape": 0.29}), BASELINES)        # 3.3% better only
    assert (d.champion, d.promoted) == ("ses", False)
    assert len(failed(d)) == 1 and "WAPE" in failed(d)[0]


def test_refused_when_the_bias_is_too_large():
    d = decide(table({**GOOD, "bias": -0.12}), BASELINES)
    assert (d.champion, d.promoted) == ("ses", False)
    assert len(failed(d)) == 1 and "bias -12.0%" in failed(d)[0]


def test_refused_when_the_range_is_over_confident():
    for cov in (0.65, float("nan")):
        d = decide(table({**GOOD, "coverage_80": cov}), BASELINES)
        assert (d.champion, d.promoted) == ("ses", False)
        assert len(failed(d)) == 1 and "coverage" in failed(d)[0]


def test_refused_when_the_pinball_loss_is_worse_than_the_bar():
    d = decide(table({**GOOD, "pinball": 31.0}), BASELINES)
    assert (d.champion, d.promoted) == ("ses", False)
    assert len(failed(d)) == 1 and "pinball loss 31.00 vs the bar's 30.00" in failed(d)[0]


def test_over_coverage_alone_warns_but_still_promotes():
    d = decide(table({**GOOD, "coverage_80": 0.95}), BASELINES)
    assert (d.champion, d.promoted) == ("lgbm_global", True)
    assert len(d.warnings) == 1 and "95.0%" in d.warnings[0] and "lgbm_global" in d.warnings[0]


def test_a_refused_over_covering_challenger_is_still_warned_about():
    d = decide(table({**GOOD, "coverage_80": 0.95, "bias": 0.2}), BASELINES)
    assert d.promoted is False
    assert any(w.startswith("challenger lgbm_global") for w in d.warnings)


def test_the_champion_is_warned_about_when_the_bar_itself_is_out_of_range():
    d = decide(table({**GOOD, "wape": 0.29}, bar={"coverage_80": 0.93, "bias": -0.15}), BASELINES)
    assert (d.champion, d.promoted) == ("ses", False)
    champion_warnings = [w for w in d.warnings if w.startswith("champion ses")]
    assert len(champion_warnings) == 2
    assert any("bias -15.0%" in w for w in champion_warnings)
    assert any("93.0%" in w for w in champion_warnings)


def test_keeping_the_bar_is_worded_as_the_gate_working():
    d = decide(table({**GOOD, "bias": 0.5}), BASELINES)
    assert "not a failure" in d.reasons[-1]


def test_no_challenger_keeps_the_best_baseline():
    only = table(GOOD)
    only = only[only["model_name"].isin(BASELINES)]
    d = decide(only, BASELINES)
    assert (d.champion, d.challenger, d.promoted) == ("ses", None, False)
