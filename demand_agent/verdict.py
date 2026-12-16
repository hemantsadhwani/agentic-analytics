"""The verdict, by code: every model's error on the series, the miss on the month, the rule.

Input: the re-test's rows for ONE series at its own level (every model, every backtest
origin, every step; ``forecasting.scoring.level_frame`` has summed them up the hierarchy) and
the store's own record for the month. Output: the contract's ``ModelRow`` list, ``Miss``,
the best other model, its gain and the verdict, then the reasons as plain lines.

The rules (frozen; thresholds in ``rules.py``):

* per model, over all origins and steps: ``wape = sum|yhat - actual| / sum|actual|`` and
  ``bias = sum(yhat - actual) / sum|actual|``;
* on the month, one month ahead (step 1): ``error = yhat - actual``, in percent of the actual;
* ``typical`` = the median of the champion's step-1 ``|error| / |actual|`` over the OTHER
  months (a month with no sales has no percent and is left out); ``times = miss / typical``;
* ``best_other`` = the non-champion model with the lowest WAPE, ties broken by name;
  ``gain = 1 - wape(best_other) / wape(champion)``, in percent;
* ``closer`` = non-champion models whose miss on the month is under half the champion's;
* ``re_evaluate`` if gain >= the gate's margin, else ``watch`` if times >= 2, else ``keep``.

Numbers are rounded once, here, to what is shown (units whole, percents and "times" to one
decimal), and the verdict is decided on the rounded figures: anyone who re-checks the artifact
with the same rules gets the same verdict.

**Why some series tie exactly (a gain of 0.0).** A series with under ``MIN_HISTORY`` months
at a backtest origin is forecast by the ``mean3`` fallback whatever the model
(``forecasting/backtest.py``). Series that start late (the United Kingdom, France and
Australia series here) are short at every origin, so every model gives the same numbers and
the same WAPE. The tie-break by name then picks ``auto_ets``.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from demand_agent import rules
from demand_agent.contracts import Miss, ModelRow, Record


@dataclass
class Computed:
    models: list[ModelRow]
    miss: Miss
    best_other: str
    gain_pct: float
    verdict: str
    champion_forecast: float            # the re-test's own one-month-ahead forecast, unrounded
    origins: list[str] = field(default_factory=list)
    has_typical: bool = True


def r1(x: float) -> float:
    return float(round(float(x), 1)) + 0.0          # + 0.0: never show "-0.0"


def pct_of(error: float, actual: float) -> float:
    return 100.0 * error / max(abs(actual), rules.UNIT_FLOOR)


def month_words(period: str) -> str:
    """"2013-06" -> "June 2013"."""
    return f"{calendar.month_name[int(period[5:7])]} {period[:4]}"


def record_of(p10: float, p50: float, p90: float, actual: float, band_level: int) -> Record:
    """The store's own row as the contract's ``Record`` (the forecast is the store's p50)."""
    return Record(forecast_p50=float(p50), p10=float(p10), p90=float(p90), actual=float(actual),
                  band_level=band_level, inside_band=bool(p10 <= actual <= p90),
                  error_pct=r1(pct_of(p50 - actual, actual)))


def compute(rows: pd.DataFrame, champion: str, period: str, baselines: tuple[str, ...],
            order: list[str]) -> Computed:
    """Apply the rules to one series' re-test rows (see the module docstring)."""
    stats: dict[str, dict[str, float]] = {}
    for name in order:
        g = rows[rows["model_name"] == name]
        if g.empty:
            raise ValueError(f"the re-test has no rows for model {name}")
        denom = max(float(g["actual"].abs().sum()), rules.UNIT_FLOOR)
        month = g[(g["step"] == 1) & (g["period"] == period)]
        if len(month) != 1:
            raise ValueError(f"model {name} has {len(month)} one-month-ahead rows for {period}")
        m = month.iloc[0]
        stats[name] = {"wape": float((g["yhat"] - g["actual"]).abs().sum()) / denom,
                       "bias": float((g["yhat"] - g["actual"]).sum()) / denom,
                       "yhat": float(m["yhat"]), "error": float(m["yhat"] - m["actual"]),
                       "actual": float(m["actual"])}
    ch = stats[champion]
    others = [n for n in order if n != champion]
    best = min(others, key=lambda n: (stats[n]["wape"], n))
    gain = 0.0 if ch["wape"] == 0 else 100.0 * (1.0 - stats[best]["wape"] / ch["wape"])
    miss = abs(pct_of(ch["error"], ch["actual"]))
    rest = rows[(rows["model_name"] == champion) & (rows["step"] == 1)
                & (rows["period"] != period) & (rows["actual"] != 0)]
    typical = float(np.median((rest["yhat"] - rest["actual"]).abs() / rest["actual"].abs())) * 100 \
        if len(rest) else 0.0
    times = miss / typical if typical > 0 else 0.0
    closer = sorted(n for n in others
                    if abs(stats[n]["error"]) < rules.CLOSER_SHARE * abs(ch["error"]))
    gain_r, times_r = r1(gain), r1(times)
    verdict = ("re_evaluate" if gain_r >= rules.GAIN_PCT
               else "watch" if times_r >= rules.WATCH_TIMES else "keep")
    ranked = [champion] + sorted(others, key=lambda n: (stats[n]["wape"], n))
    models = [ModelRow(model_name=n, is_champion=n == champion, is_baseline=n in baselines,
                       wape_pct=r1(100 * stats[n]["wape"]), bias_pct=r1(100 * stats[n]["bias"]),
                       forecast=r1(stats[n]["yhat"]),
                       error_pct=r1(pct_of(stats[n]["error"], stats[n]["actual"])))
              for n in ranked]
    return Computed(models=models,
                    miss=Miss(abs_error_pct=r1(miss), typical_abs_error_pct=r1(typical),
                              times_typical=times_r, closer_models=closer),
                    best_other=best, gain_pct=gain_r, verdict=verdict,
                    champion_forecast=ch["yhat"],
                    origins=sorted(str(c) for c in rows["cutoff"].unique()),
                    has_typical=typical > 0)


def units(x: float) -> str:
    return f"{x:,.0f}"


def reasons(period: str, record: Record, champion: str, c: Computed) -> list[str]:
    """Three or four lines, each with its numbers, then the verdict's closing line."""
    over = "over" if record.forecast_p50 >= record.actual else "under"
    lines = [f"The forecast for {month_words(period)} was {units(record.forecast_p50)} units; the "
             f"actual was {units(record.actual)} ({abs(record.error_pct):.1f}% {over}). The "
             f"{record.band_level}% band was {units(record.p10)} to {units(record.p90)}."]
    if c.has_typical:
        lines.append(f"This miss is {c.miss.times_typical:.1f} times the champion's typical "
                     f"one-month miss on this series ({c.miss.typical_abs_error_pct:.1f}%).")
    if c.gain_pct > 0:
        lines.append(f"{c.best_other} beats {champion} on this series: its WAPE is "
                     f"{c.gain_pct:.1f}% lower.")
    elif c.gain_pct == 0:
        lines.append(f"No other model beats {champion} on this series: the best, {c.best_other}, "
                     "has the same WAPE.")
    else:
        lines.append(f"No other model beats {champion} on this series: the best, {c.best_other}, "
                     f"has a WAPE {abs(c.gain_pct):.1f}% higher.")
    k, n = len(c.models) - 1, len(c.miss.closer_models)
    lines.append(f"{n} of {k} other models missed this month by less than half as much"
                 + (f": {', '.join(c.miss.closer_models)}." if n else "."))
    lines.append(closing(c))
    return lines


def closing(c: Computed) -> str:
    if c.verdict == "re_evaluate":
        return (f"Verdict: {rules.PHRASES['re_evaluate']}. {c.best_other} has a WAPE "
                f"{c.gain_pct:.1f}% lower on it, at or above the gate's {rules.GAIN_PCT:.0f}% "
                "margin.")
    if c.verdict == "watch":
        return (f"Verdict: {rules.PHRASES['watch']}. The miss is unusual, and no model would have "
                "done better by the gate's margin.")
    return f"Verdict: {rules.PHRASES['keep']}."


def facts(series_id: str, period: str, record: Record, champion: str, c: Computed) -> dict[str, Any]:
    """Everything the note may use, computed by code. No text from the request is here: the
    series id is the store's own (the worker reads it from the ``series`` table)."""
    return {
        "series": series_id, "month": month_words(period), "verdict": c.verdict,
        "verdict_phrase": rules.PHRASES[c.verdict],
        "forecast_units": round(record.forecast_p50), "actual_units": round(record.actual),
        "miss_pct": abs(record.error_pct),
        "direction": "over" if record.forecast_p50 >= record.actual else "under",
        "band_level_pct": record.band_level, "band_low_units": round(record.p10),
        "band_high_units": round(record.p90),
        "times_typical": c.miss.times_typical if c.has_typical else None,
        "typical_miss_pct": c.miss.typical_abs_error_pct if c.has_typical else None,
        "champion": champion, "best_other": c.best_other,
        "best_other_wape_vs_champion_pct": c.gain_pct,
        "other_models": len(c.models) - 1,
        "closer_models": c.miss.closer_models,
        "gate_margin_pct": rules.GAIN_PCT,
    }


def allowed_numbers(period: str, record: Record, c: Computed) -> set[str]:
    """Every number the note may write, as text with no sign and no thousands separator,
    rounded as the reasons round it: units whole, percents and "times" to one decimal (a
    trailing ".0" may be left out)."""
    out: set[str] = set()

    def whole(x: float) -> None:
        out.add(f"{abs(x):.0f}")

    def one(x: float) -> None:
        s = f"{abs(x):.1f}"
        out.add(s)
        if s.endswith(".0"):
            out.add(s[:-2])

    for x in (record.forecast_p50, record.actual, record.p10, record.p90):
        whole(x)
    for m in c.models:
        whole(m.forecast)
        one(m.wape_pct)
        one(m.bias_pct)
        one(m.error_pct)
    for x in (record.error_pct, c.miss.abs_error_pct, c.miss.typical_abs_error_pct,
              c.miss.times_typical, c.gain_pct, rules.GAIN_PCT, rules.WATCH_TIMES):
        one(x)
    for n in (record.band_level, len(c.models), len(c.models) - 1, len(c.miss.closer_models),
              int(period[:4])):
        out.add(str(n))
    return out
