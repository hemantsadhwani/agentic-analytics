"""The promotion gate: does a model earn the right to replace the best simple rule?

* **The bar** is the best baseline (naive, mean3, seasonal naive, SES) by bottom-level WAPE.
* **The challenger** is the best non-baseline model by bottom-level WAPE.
* The challenger becomes champion only if ALL of these hold, on the same bottom-level rows:

  1. its WAPE is at least ``GATE_MIN_WAPE_GAIN`` (5%) lower than the bar's, relative;
  2. its |bias| is at most ``GATE_MAX_ABS_BIAS`` (10%);
  3. its 80% range holds at least ``GATE_COVERAGE_LOW`` (70%) of actuals: not over-confident;
  4. its pinball loss is no worse than the bar's: its ranges are at least as good as the
     incumbent's. Pinball punishes both missing the actual and a range that is too wide.

Otherwise the bar stays champion. That is the gate working, not the pipeline failing: a
simple rule that is as good is cheaper to run and easier to explain, so it keeps the job.

A range that is too WIDE (coverage above ``COVERAGE_WARN_HIGH``) is less useful but does not
mislead, so it is a warning, not a block. The final champion, whichever model it is, is
also warned about if its bias or coverage is outside the healthy band.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd

from forecasting import config
from forecasting.hierarchy import BOTTOM


@dataclass
class GateDecision:
    champion: str
    challenger: str | None
    promoted: bool
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _best(bottom: pd.DataFrame) -> pd.Series:
    """The row with the lowest WAPE (ties broken by name, so the result is stable)."""
    return bottom.sort_values(["wape", "model_name"]).iloc[0]


def _tests(ch: pd.Series, bar: pd.Series) -> list[tuple[bool, str]]:
    """Each rule as (passed, plain-English sentence with the numbers)."""
    gain = 1 - ch["wape"] / bar["wape"]
    low = config.GATE_COVERAGE_LOW
    return [
        (gain >= config.GATE_MIN_WAPE_GAIN,
         f"WAPE {ch['wape']:.1%} vs the bar's {bar['wape']:.1%}: {gain:+.1%} relative "
         f"improvement (needs at least {config.GATE_MIN_WAPE_GAIN:.0%})"),
        (abs(ch["bias"]) <= config.GATE_MAX_ABS_BIAS,
         f"bias {ch['bias']:+.1%} (needs within ±{config.GATE_MAX_ABS_BIAS:.0%})"),
        (not math.isnan(ch["coverage_80"]) and ch["coverage_80"] >= low,
         f"80% range coverage {ch['coverage_80']:.1%} on held-out origins (needs at least {low:.0%})"),
        (not math.isnan(ch["pinball"]) and ch["pinball"] <= bar["pinball"],
         f"pinball loss {ch['pinball']:.2f} vs the bar's {bar['pinball']:.2f} (needs no worse)"),
    ]


def health_warnings(row: pd.Series, role: str) -> list[str]:
    """Warnings (never blocks) about one model's bias and coverage."""
    name, cov, out = row["model_name"], row["coverage_80"], []
    if abs(row["bias"]) > config.GATE_MAX_ABS_BIAS:
        out.append(f"{role} {name}: bias {row['bias']:+.1%} is beyond ±{config.GATE_MAX_ABS_BIAS:.0%}.")
    if math.isnan(cov):
        out.append(f"{role} {name}: coverage could not be measured.")
    elif cov < config.GATE_COVERAGE_LOW:
        out.append(f"{role} {name}: coverage {cov:.1%} is under {config.GATE_COVERAGE_LOW:.0%}; "
                   "its ranges are over-confident.")
    elif cov > config.COVERAGE_WARN_HIGH:
        out.append(f"{role} {name}: coverage {cov:.1%} is above {config.COVERAGE_WARN_HIGH:.0%}; "
                   "its ranges are wider than they need to be (cautious, not misleading).")
    return out


def _challenger_warnings(ch: pd.Series) -> list[str]:
    if not math.isnan(ch["coverage_80"]) and ch["coverage_80"] > config.COVERAGE_WARN_HIGH:
        return [f"challenger {ch['model_name']}: coverage {ch['coverage_80']:.1%} is above "
                f"{config.COVERAGE_WARN_HIGH:.0%} (too cautious; a warning, not a block)."]
    return []


def decide(table: pd.DataFrame, baselines: tuple[str, ...]) -> GateDecision:
    """Apply the gate to the metrics table (one row per model × level)."""
    bottom = table[table["level"] == BOTTOM]
    bar = _best(bottom[bottom["model_name"].isin(baselines)])
    others = bottom[~bottom["model_name"].isin(baselines)]
    lead = f"The bar is {bar['model_name']} (best baseline, WAPE {bar['wape']:.1%} at the bottom level)."
    if others.empty:
        return GateDecision(bar["model_name"], None, False,
                            [lead, "No challenger was trained, so the bar stays champion."],
                            health_warnings(bar, "champion"))
    ch = _best(others)
    tests = _tests(ch, bar)
    promoted = all(ok for ok, _ in tests)
    reasons = [lead] + [f"{'PASS' if ok else 'FAIL'}: {ch['model_name']} {text}" for ok, text in tests]
    if promoted:
        reasons.append(f"{ch['model_name']} passed every rule and is promoted to champion.")
    else:
        reasons.append(f"{ch['model_name']} did not pass every rule, so {bar['model_name']} stays "
                       "champion. This is the gate doing its job, not a failure.")
    champion = ch if promoted else bar
    warnings = health_warnings(champion, "champion")
    if not promoted:                       # if promoted, the champion warnings already cover it
        warnings += _challenger_warnings(ch)
    return GateDecision(champion["model_name"], ch["model_name"], promoted, reasons, warnings)
