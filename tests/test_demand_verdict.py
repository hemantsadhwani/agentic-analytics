"""The review's frozen rules (``demand_agent/verdict.py`` + ``rules.py``, ADR-0036), on hand-built frames.

Every frame here is four months of one series, one month ahead, actual 100 a month unless a
test says otherwise; the month under review is the last. Champion WAPE and the others' WAPE
are chosen so each threshold is hit exactly, or missed by the smallest step the rounding shows.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pandas as pd
import pytest

from demand_agent import rules
from demand_agent import verdict as v
from demand_agent.note import _NUMBER, check_note

ROOT = Path(__file__).resolve().parent.parent
PERIODS = ["2013-03", "2013-04", "2013-05", "2013-06"]
MONTH = PERIODS[-1]
CUTOFFS = ["2013-02", "2013-03", "2013-04", "2013-05"]


def frame(models: dict[str, list[float]], actuals: list[float] | None = None) -> pd.DataFrame:
    actuals = actuals or [100.0] * len(PERIODS)
    return pd.DataFrame([{"series_id": "total", "model_name": name, "cutoff": c, "step": 1,
                          "period": p, "yhat": y, "actual": a}
                         for name, ys in models.items()
                         for c, p, y, a in zip(CUTOFFS, PERIODS, ys, actuals, strict=True)])


def compute(models: dict[str, list[float]], actuals: list[float] | None = None) -> v.Computed:
    return v.compute(frame(models, actuals), "champ", MONTH, ("naive",), list(models))


def record(c_month: float, actual: float = 100.0) -> v.Record:
    return v.record_of(actual - 30, c_month, actual - 20, actual, 80) if c_month > actual \
        else v.record_of(actual + 20, c_month, actual + 30, actual, 80)


# --- re_evaluate: the gate's own margin ----------------------------------------------------------

def test_re_evaluate_at_exactly_the_gate_margin() -> None:
    c = compute({"champ": [110] * 4, "ets": [109.5] * 4})      # WAPE 10.0% vs 9.5%: 5% lower
    assert c.gain_pct == 5.0 == rules.GAIN_PCT
    assert c.best_other == "ets" and c.verdict == "re_evaluate"


def test_just_under_the_margin_is_not_re_evaluate() -> None:
    c = compute({"champ": [110] * 4, "ets": [109.52] * 4})     # 4.8% lower
    assert c.gain_pct == 4.8 and c.verdict == "keep"


def test_the_verdict_is_decided_on_the_rounded_gain() -> None:
    c = compute({"champ": [110] * 4, "ets": [109.504] * 4})    # 4.96% lower, shown as 5.0
    assert c.gain_pct == 5.0 and c.verdict == "re_evaluate"


def test_re_evaluate_comes_before_watch() -> None:
    c = compute({"champ": [110, 110, 110, 130], "ets": [104] * 4})
    assert c.miss.times_typical >= rules.WATCH_TIMES and c.gain_pct >= rules.GAIN_PCT
    assert c.verdict == "re_evaluate"


# --- watch: twice the typical miss -----------------------------------------------------------

def test_watch_at_exactly_two_times_typical() -> None:
    c = compute({"champ": [110, 110, 110, 120], "ets": [112] * 4})
    assert c.miss.abs_error_pct == 20.0 and c.miss.typical_abs_error_pct == 10.0
    assert c.miss.times_typical == 2.0 and c.gain_pct == 4.0
    assert c.verdict == "watch"


def test_just_under_two_times_typical_is_keep() -> None:
    c = compute({"champ": [110, 110, 110, 119.4], "ets": [112] * 4})
    assert c.miss.times_typical == 1.9 and c.gain_pct < rules.GAIN_PCT
    assert c.verdict == "keep"


def test_typical_is_the_median_of_the_other_months_only() -> None:
    c = compute({"champ": [105, 110, 190, 120], "ets": [150] * 4})
    assert c.miss.typical_abs_error_pct == 10.0          # median of 5, 10, 90; the month is out
    assert c.miss.times_typical == 2.0


def test_keep() -> None:
    c = compute({"champ": [110] * 4, "ets": [115] * 4, "naive": [120] * 4})
    assert c.verdict == "keep" and c.gain_pct == -50.0 and c.best_other == "ets"
    lines = v.reasons(MONTH, record(110), "champ", c)
    assert lines[-1] == "Verdict: keep the champion."
    assert "has a WAPE 50.0% higher" in lines[2]


# --- the per-model figures -------------------------------------------------------------------

def test_wape_and_bias_over_every_row_and_the_ranked_rows() -> None:
    c = compute({"champ": [110, 90, 110, 120], "naive": [100, 100, 100, 101], "ets": [95] * 4})
    rows = {m.model_name: m for m in c.models}
    assert rows["champ"].wape_pct == 12.5 and rows["champ"].bias_pct == 7.5
    assert rows["ets"].bias_pct == -5.0 and rows["naive"].wape_pct == 0.2   # 0.25, half to even
    assert [m.model_name for m in c.models] == ["champ", "naive", "ets"]    # champion, then WAPE
    assert rows["champ"].is_champion and rows["naive"].is_baseline and not rows["ets"].is_baseline
    assert rows["champ"].forecast == 120.0 and rows["champ"].error_pct == 20.0
    assert c.origins == CUTOFFS and c.champion_forecast == 120.0


def test_a_tie_is_broken_by_name() -> None:
    c = compute({"champ": [110] * 4, "b_model": [105] * 4, "a_model": [105] * 4})
    assert c.best_other == "a_model"
    assert [m.model_name for m in c.models] == ["champ", "a_model", "b_model"]


def test_a_tie_with_the_champion_is_a_gain_of_zero() -> None:
    c = compute({"champ": [110] * 4, "ets": [110] * 4})
    assert c.gain_pct == 0.0 and c.best_other == "ets"
    assert "has the same WAPE" in v.reasons(MONTH, record(110), "champ", c)[2]


def test_closer_models_missed_by_under_half_the_champions_miss() -> None:
    c = compute({"champ": [110, 110, 110, 120], "near": [110, 110, 110, 109.9],
                 "half": [110, 110, 110, 110], "under": [110, 110, 110, 90.1],
                 "far": [110, 110, 110, 70]})
    assert c.miss.closer_models == ["near", "under"]          # 10 is not under half of 20
    assert "2 of 4 other models missed this month by less than half as much: near, under." in \
        v.reasons(MONTH, record(120), "champ", c)


# --- months with no sales: the unit floor ----------------------------------------------------

def test_a_zero_actual_takes_its_percent_against_one_unit() -> None:
    assert rules.UNIT_FLOOR == 1.0
    assert v.pct_of(5, 0) == 500.0 and v.pct_of(5, 0.4) == 500.0 and v.pct_of(-5, 2) == -250.0
    r = v.record_of(1, 5, 4, 0, 80)
    assert r.error_pct == 500.0 and not r.inside_band
    c = compute({"champ": [110, 110, 110, 5], "ets": [112, 112, 112, 3]},
                actuals=[100, 100, 100, 0])
    assert c.miss.abs_error_pct == 500.0 and c.miss.typical_abs_error_pct == 10.0
    assert c.miss.times_typical == 50.0
    assert [m.error_pct for m in c.models] == [500.0, 300.0]


def test_a_series_with_no_sales_elsewhere_has_no_typical_miss() -> None:
    c = compute({"champ": [2, 2, 2, 5], "ets": [3, 3, 3, 3]}, actuals=[0, 0, 0, 0])
    assert not c.has_typical and c.miss.typical_abs_error_pct == 0.0 and c.miss.times_typical == 0.0
    assert c.verdict in ("keep", "re_evaluate")        # never "watch" without a typical miss
    lines = v.reasons(MONTH, v.record_of(1, 5, 4, 0, 80), "champ", c)
    assert not any("typical" in line for line in lines)
    assert v.facts("total", MONTH, v.record_of(1, 5, 4, 0, 80), "champ", c)["times_typical"] is None


def test_missing_rows_are_an_error_not_a_verdict() -> None:
    f = frame({"champ": [110] * 4, "ets": [105] * 4})
    with pytest.raises(ValueError, match="no rows for model arima"):
        v.compute(f, "champ", MONTH, (), ["champ", "ets", "arima"])
    with pytest.raises(ValueError, match="one-month-ahead rows"):
        v.compute(f, "champ", "2013-07", (), ["champ", "ets"])


# --- the numbers a note may use ---------------------------------------------------------------

CASES = {
    "re_evaluate": ({"champ": [110, 110, 110, 130], "ets": [104] * 4, "naive": [108] * 4}, 130.0),
    "watch": ({"champ": [110, 110, 110, 120], "ets": [112] * 4}, 120.0),
    "keep": ({"champ": [110] * 4, "ets": [115] * 4, "naive": [120] * 4}, 110.0),
}


def _norm(tok: str) -> str:
    return tok.lstrip("+-−").replace(",", "")


@pytest.mark.parametrize("which", list(CASES))
def test_every_number_in_the_reasons_is_an_allowed_number(which) -> None:
    models, p50 = CASES[which]
    c = compute(models)
    rec = record(p50)
    lines = v.reasons(MONTH, rec, "champ", c)
    allowed = v.allowed_numbers(MONTH, rec, c)
    assert c.verdict == which and lines[-1].startswith(f"Verdict: {rules.PHRASES[which]}.")
    numbers = [_norm(t) for t in _NUMBER.findall(" ".join(lines))]
    assert numbers and set(numbers) <= allowed
    assert not [p for p in check_note(" ".join(lines), which, allowed) if "number" in p]


@pytest.mark.parametrize("which", list(CASES))
def test_allowed_numbers_are_only_figures_code_computed(which) -> None:
    models, p50 = CASES[which]
    c = compute(models)
    rec = record(p50)
    computed = [rec.forecast_p50, rec.actual, rec.p10, rec.p90, rec.error_pct, rec.band_level,
                c.miss.abs_error_pct, c.miss.typical_abs_error_pct, c.miss.times_typical,
                c.gain_pct, rules.GAIN_PCT, rules.WATCH_TIMES, len(c.models), len(c.models) - 1,
                len(c.miss.closer_models), int(MONTH[:4])]
    for m in c.models:
        computed += [m.forecast, m.wape_pct, m.bias_pct, m.error_pct]
    allowed = v.allowed_numbers(MONTH, rec, c)
    for a in allowed:
        assert any(abs(float(a) - abs(x)) < 0.051 or f"{abs(x):.0f}" == a for x in computed), a
    for stranger in ("12000", "101", "7.7", "33.3"):
        assert stranger not in allowed


def test_the_facts_carry_no_request_text_and_the_verdict_phrase() -> None:
    c = compute(CASES["watch"][0])
    f = v.facts("total", MONTH, record(120), "champ", c)
    assert f["verdict"] == "watch" and f["verdict_phrase"] == "watch this series"
    assert f["month"] == "June 2013" and f["gate_margin_pct"] == rules.GAIN_PCT
    assert f["forecast_units"] == 120 and f["direction"] == "over"


# --- the margin is the gate's, read and never retyped ---------------------------------------

def test_the_gain_margin_is_read_from_the_forecasting_config() -> None:
    from forecasting import config
    assert rules.GAIN_PCT == 100 * config.GATE_MIN_WAPE_GAIN
    tree = ast.parse((ROOT / "demand_agent" / "rules.py").read_text(encoding="utf-8"))
    imported = {(n.module, a.name) for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                for a in n.names}
    assert ("forecasting.config", "GATE_MIN_WAPE_GAIN") in imported
    assign = next(n for n in tree.body if isinstance(n, ast.Assign)
                  and any(getattr(t, "id", "") == "GAIN_PCT" for t in n.targets))
    assert "GATE_MIN_WAPE_GAIN" in {getattr(n, "id", "") for n in ast.walk(assign.value)}
    for path in ("verdict.py", "note.py", "worker.py"):
        src = ast.parse((ROOT / "demand_agent" / path).read_text(encoding="utf-8"))
        in_slices = {id(c) for s in ast.walk(src) if isinstance(s, ast.Slice)
                     for c in ast.walk(s)}                     # period[5:7] is not a margin
        literals = {n.value for n in ast.walk(src) if isinstance(n, ast.Constant)
                    and isinstance(n.value, int | float) and not isinstance(n.value, bool)
                    and id(n) not in in_slices}
        assert not literals & {5, 0.05}, f"{path} retypes the gate's margin"


def test_a_different_gate_margin_moves_the_review_with_it(monkeypatch) -> None:
    from forecasting import config
    try:
        monkeypatch.setattr(config, "GATE_MIN_WAPE_GAIN", 0.10)
        importlib.reload(rules)
        assert rules.GAIN_PCT == 10.0
        c = compute({"champ": [110] * 4, "ets": [109.5] * 4})
        assert c.gain_pct == 5.0 and c.verdict == "keep"
        assert "10.0" in v.allowed_numbers(MONTH, record(110), c)
    finally:
        monkeypatch.undo()
        importlib.reload(rules)
    assert rules.GAIN_PCT == 5.0
