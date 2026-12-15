"""Lines written by code, and the facts behind every number in them.

    ln = Lines(scope)
    ln.add(f"{ln.money('total_a', 5197154.91)} to ...")     # "5,197,155", fact total_a kept
    ln.facts       # {"total_a": 5197154.91, ...}: what the number checker accepts

Every number that goes into a line goes through ``Lines``, which keeps its full value as a
fact. The writer's summary is then checked against exactly the numbers the lines show
(``check.check_section``), so a summary can round a line's number but never bring its own.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from agentic_reporting.investigate.plan import Member, Period, Scope


def nice(p: Period) -> str:
    """A period as people say it: "December 2013", "Q1 2013", "2013", else its dates."""
    s, e = date.fromisoformat(p.start), date.fromisoformat(p.end)
    month_end = e.day == calendar.monthrange(e.year, e.month)[1]
    if s.day == 1 and month_end and s.year == e.year:
        if s.month == e.month:
            return s.strftime("%B %Y")
        if e.month - s.month == 2 and s.month % 3 == 1:
            return f"Q{(s.month - 1) // 3 + 1} {s.year}"
        if s.month == 1 and e.month == 12:
            return str(s.year)
    return f"{p.start} to {p.end}"


def plain_label(label: str) -> str:
    """"Total sales (USD)" -> "Total sales"."""
    return re.sub(r"\s*\(.*?\)\s*$", "", label).strip()


def direction(change: float | None) -> str:
    return "rise" if (change or 0) > 0 else "fall"


@dataclass
class Lines:
    scope: Scope
    lines: list[str] = field(default_factory=list)
    facts: dict[str, float] = field(default_factory=dict)
    names: set[str] = field(default_factory=set)

    def _key(self, key: str) -> str:
        k, n = key, 1
        while k in self.facts:
            n += 1
            k = f"{key}~{n}"
        return k

    def value(self, key: str, v: float | None, *, signed: bool = False) -> str:
        """A value in the metric's unit: whole numbers from 100 up, else two decimals; a
        percent metric in percentage points."""
        if v is None:
            return "no data"
        self.facts[self._key(key)] = float(v)
        if not self.scope.additive:
            text = f"{abs(v):,.1f}"
            sign = ("+" if v > 0 else "-" if v < 0 else "") if signed else ("-" if v < 0 else "")
            return f"{sign}{text}" + (" points" if signed else "%")
        text = f"{abs(v):,.0f}" if abs(v) >= 100 or float(v).is_integer() else f"{abs(v):,.2f}"
        sign = ("+" if v > 0 else "-" if v < 0 else "") if signed else ("-" if v < 0 else "")
        return sign + text

    def pct(self, key: str, v: float | None, *, signed: bool = True) -> str:
        """A percent already in percent units (63.9 means 63.9%)."""
        if v is None:
            return ""
        self.facts[self._key(key)] = float(round(v, 1))
        sign = ("+" if v > 0 else "-" if v < 0 else "") if signed else ""
        return f"{sign}{abs(v):.1f}%"

    def add(self, text: str) -> None:
        self.lines.append(text)

    def name(self, *names: str | None) -> None:
        self.names |= {n for n in names if n}

    def member(self, key: str, m: Member, total_change: float | None,
               whole: float | None = None, inside: str | None = None) -> str:
        """"Reseller: 3,416,235 to 0, change -3,416,235, 102.8% of the fall". Inside a
        drill-down (``inside``), the share is of the change inside that part, and ``whole``
        (the scope's total change) adds the share of the whole change."""
        self.name(m.label, inside)
        text = (f"{m.label}: {self.value(key + '.a', m.a)} to {self.value(key + '.b', m.b)}, "
                f"change {self.value(key + '.change', m.change, signed=True)}")
        if m.share is not None and m.change:
            if m.share > 0:
                text += f", {self.pct(key + '.share', 100 * m.share, signed=False)} of the " \
                        f"{direction(total_change)}" + (f" inside {inside}" if inside else "")
                if inside and whole and m.change / whole > 0:
                    text += (f", {self.pct(key + '.whole', 100 * m.change / whole, signed=False)}"
                             f" of the whole {direction(whole)}")
            else:
                text += ", moved the other way"
        return text


def table_value(v: Any) -> Any:
    """A cell for the finding's table: money and units rounded for display."""
    if isinstance(v, float):
        return round(v, 2)
    return v
