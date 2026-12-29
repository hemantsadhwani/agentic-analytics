"""Is it a forecast question, and which months does it mean? Word lists and date arithmetic, no model."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from agentic_reporting.agents.sales_chat.timeframe import NUM_WORDS, resolve

_N = r"(\d{1,2}|" + "|".join(NUM_WORDS) + r")"
NEXT_RE = re.compile(rf"\bnext\s+(?:{_N}\s+)?(month|quarter|year)s?\b", re.I)
ROUTE_RE = re.compile(r"\b(?:forecast\w*|predict\w*|projection\w*|projected|expect\w*|outlook"
                      r"|backtest\w*)\b", re.I)


def is_forecast_question(question: str) -> bool:
    """Forecast words (forecast, predicted, projection, projected, expect(ed), outlook,
    backtest) or a future time phrase ("next month", "next quarter", "next 2 months",
    "next year"). Whole words, any case. No model.

    "Demand" alone does not route here: "demand for Bikes last month" is about the past, and
    is answered from the warehouse as units sold (``demand`` is a synonym of ``total_units``)."""
    return bool(ROUTE_RE.search(question) or NEXT_RE.search(question))


def add_months(month: str, n: int) -> str:
    y, m = divmod(int(month[:4]) * 12 + int(month[5:7]) - 1 + n, 12)
    return f"{y:04d}-{m + 1:02d}"


def time_slots(rest: str, anchor: str) -> tuple[dict[str, Any], str | None]:
    """``next quarter`` → horizon 3; ``next month`` → horizon 1 and that month; a past or
    named period ("last month", "Q4 2013", "January 2014") → from/to months. ``anchor`` is
    the store's ``trained_through`` month: "next month" is the month after it."""
    if m := NEXT_RE.search(rest):
        n = (int(m.group(1)) if (m.group(1) or "").isdigit() else NUM_WORDS.get(m.group(1), 1)
             ) * {"month": 1, "quarter": 3, "year": 12}[m.group(2).lower()]
        first, last = add_months(anchor, 1), add_months(anchor, n)
        slots: dict[str, Any] = {"horizon_months": n, **({"period": first} if n == 1 else {})}
        span = first if n == 1 else f"{first} to {last}"
        return slots, (f"'{m.group(0)}' read as {n} month(s) after {anchor}, the last month "
                       f"the model saw: {span}")
    y, mo = int(anchor[:4]), int(anchor[5:7])
    end = date(y + mo // 12, mo % 12 + 1, 1).toordinal() - 1      # last day of the anchor month
    tr = resolve(rest, date.fromordinal(end))
    if not tr:
        return {}, None
    first, last = tr.start[:7], tr.end[:7]
    slots = {"from_period": first, "to_period": last, **({"period": first} if first == last
                                                          else {})}
    return slots, (f"'{tr.phrase}' read as {first}" + (f" to {last}" if last != first else "")
                   + f" ({tr.rule}; relative words count back from {anchor})")
