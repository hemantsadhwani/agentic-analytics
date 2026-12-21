"""Write ``model_card.md``: what this run forecasts, how well, and what it cannot do.

A model card is the one page a reviewer reads before trusting a model. It is rebuilt on every
run from the run's own numbers, so it can never drift from the store.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from forecasting.config import FIRST_MONTH
from forecasting.gate import GateDecision

LIMITS = [
    "Step changes in 2013: internet sales of accessories and clothing started in December 2012 "
    "and internet units grew roughly tenfold in 2013. Models trained mostly on 2011-2012 see a "
    "different business from the one they forecast.",
    "Small, synthetic sample: AdventureWorks is Microsoft's demo warehouse, not real demand. "
    "Results show the method works, not that these numbers mean anything for a business.",
    "Intervals from few errors: the category level has 4 series and the total 1, so its "
    "percentiles rest on 20 and 5 errors per step; treat those intervals as rough.",
    "Fallback series (under 24 months of history) are forecast by a 3-month mean, are not "
    "scored at the bottom level, and share the champion's interval widths.",
]


def _fmt(value: Any) -> str:
    if isinstance(value, float):
        return "" if pd.isna(value) else f"{value:.3f}"
    return str(value)


def markdown_table(frame: pd.DataFrame) -> str:
    head = "| " + " | ".join(frame.columns) + " |"
    rule = "|" + "|".join("---" for _ in frame.columns) + "|"
    body = ["| " + " | ".join(_fmt(v) for v in row) + " |" for row in frame.itertuples(index=False)]
    return "\n".join([head, rule, *body])


def write_model_card(path: Path, run: dict[str, Any], catalog: pd.DataFrame, table: pd.DataFrame,
                     decision: GateDecision) -> Path:
    bottom = catalog[catalog["level"] == "category_territory"]
    counts = bottom["status"].value_counts().to_dict()
    months = int(catalog.loc[catalog["series_id"] == "total", "history_months"].iloc[0])
    short = (f"Short history: {months} months, so only {int(table['origins'].max())} backtest "
             "origins and no room to tune any model honestly.")
    lines = [
        "# Model card: demand forecast", "",
        "**What is forecast.** Monthly units (OrderQuantity, internet + reseller channels summed) "
        f"for the next {run['horizon']} months, at three levels: total, category, and category × "
        "sales territory. Forecasts are made at the bottom level and summed up.", "",
        f"**Data.** AdventureWorks DW, {FIRST_MONTH} to {run['trained_through']} "
        f"(as of {run['as_of']}). Panel hash `{run['data_hash']}`. Code commit `{run['git_commit']}`.",
        f"Bottom series: {len(bottom)} ({counts.get('ok', 0)} ok, "
        f"{counts.get('too_short', 0)} too short for a model).", "",
        f"**Models compared.** {', '.join(sorted(table['model_name'].unique()))}.", "",
        "**Backtest results** (rolling origin, horizon 3, all steps pooled; coverage and pinball "
        "on the held-out evaluation origins only):", "",
        markdown_table(table), "",
        f"**Gate decision.** Champion: `{decision.champion}` "
        f"(registry version {run['model_version']}).", "",
        *[f"- {r}" for r in decision.reasons], "",
        "**Warnings.**", "", *([f"- {w}" for w in decision.warnings] or ["- None."]), "",
        "**Known limits.**", "", *[f"- {item}" for item in [short, *LIMITS]], "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
