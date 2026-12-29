"""Lines written by code, and the facts behind every number in them.

    ln = Lines(scope)
    ln.add(f"{ln.money('total_a', 5197154.91)} to ...")     # "5,197,155", fact total_a kept
    ln.facts       # {"total_a": 5197154.91, ...}: what the number checker accepts

Every number that goes into a line goes through ``Lines``, which keeps its full value as a
fact. The writer's summary is then checked against exactly the numbers the lines show
(``check.check_section``), so a summary can round a line's number but never bring its own.

A number that belongs to one named part (a member's value, change or share) is bound to that
name (``owner=``, kept in ``owners``); a promotion's dates to the promotion (``date_owners``);
the parts that moved against the whole change are in ``against``. The checker
(``checker.attribution_problems``) uses them: a figure must sit next to its own name.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from agentic_reporting.agents.investigation.plan import Member, Period, Scope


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


def day(iso: str) -> str:
    """"2013-11-29" -> "29 November 2013"."""
    d = date.fromisoformat(iso[:10])
    return f"{d.day} {d:%B %Y}"


def plain_period(p: Period) -> str:
    """``nice``, with a custom range in plain dates: "1 November 2013 to 20 November 2013"."""
    n = nice(p)
    return f"{day(p.start)} to {day(p.end)}" if n == f"{p.start} to {p.end}" else n


def _unit(p: Period) -> str:
    """What the period is, in one word: month, quarter, year, else period."""
    n = nice(p)
    return ("quarter" if n.startswith("Q") else "year" if n.isdigit()
            else "period" if " to " in n else "month")


def gap_line(g: Any, periods: Any, material_share: float,
             num: Callable[[str, float], str] | None = None) -> str:
    """One gap (``run.Gap``) in plain words, from its own values; ``num(key, value)`` writes
    each number (the writer passes ``Lines.value`` so the number check knows them).

        December 2013 has no reseller data: reseller data ends on 29 November 2013 (31 of 31
        days missing).
        November 2013 is missing its last day of reseller data (1 of 30 days); the comparison
        keeps the full month."""
    w = num or (lambda _k, v: f"{v:,.0f}")
    p = periods.a if g.period == "a" else periods.b
    src = f"{g.source.lower()} data" if g.source else "data"
    edge = (f"{src} ends on {day(g.last)}" if g.last
            else f"{src} starts on {day(g.first)}" if g.first else "")
    n, of = g.missing_days, g.period_days
    if g.share >= material_share:
        head = (f"{nice(p)} has no {src}" if n >= of else
                f"{nice(p)} is missing {w('missing', n)} of its {w('days', of)} days of {src}")
        return (head + (f": {edge}" if edge else "")
                + f" ({w('missing', n)} of {w('days', of)} days missing).")
    which = "last" if g.last else "first"
    days = "day" if n == 1 else f"{w('missing', n)} days"
    return (f"{nice(p)} is missing its {which} {days} of {src} ({w('missing', n)} of "
            f"{w('days', of)} days); the comparison keeps the full {_unit(p)}.")


def gap_notes(gaps: list[Any], periods: Any, material_share: float) -> list[str]:
    """The data notes the page shows: one plain line per real gap (``gap_line``), the material
    ones first; no line repeated."""
    major = [gap_line(g, periods, material_share) for g in gaps if g.share >= material_share]
    minor = [gap_line(g, periods, material_share) for g in gaps if g.share < material_share]
    return list(dict.fromkeys([*major, *minor]))


def stops(gaps: list[Any], periods: Any) -> str:
    """Which source's data stops, and where, from the gaps: "reseller data stops inside
    November 2013" (its last date inside a period) or "... stops before December 2013"."""
    out: dict[str, str] = {}
    for g in gaps or []:
        if not (g.last and g.source) or g.source.lower() in out:
            continue
        inside = next((p for p in (periods.a, periods.b) if p.start <= g.last <= p.end), None)
        out[g.source.lower()] = (f"{g.source.lower()} data stops inside {nice(inside)}" if inside
                                 else f"{g.source.lower()} data stops before "
                                      f"{nice(periods.a if g.period == 'a' else periods.b)}")
    return " and ".join(out.values())


def possessive(name: str | None) -> str:
    """"Reseller" -> "Reseller's", "Touring Bikes" -> "Touring Bikes'"."""
    n = name or ""
    return n + ("'" if n.endswith("s") else "'s")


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
    owners: dict[str, set[str]] = field(default_factory=dict)      # fact key -> its names
    date_owners: dict[str, set[str]] = field(default_factory=dict)  # "2012-12-28" -> promotions
    members: set[str] = field(default_factory=set)       # the parts the mover lines name
    bases: dict[str, str] = field(default_factory=dict)  # share fact -> "whole" | the mover it is of
    insides: set[str] = field(default_factory=set)       # the movers split inside themselves
    against: set[str] = field(default_factory=set)       # ... of which moved the other way
    kinds: dict[str, str] = field(default_factory=dict)  # evidence kind -> its line, for the
    #                                                      code-written answer (writer.fallback)

    def _key(self, key: str) -> str:
        k, n = key, 1
        while k in self.facts:
            n += 1
            k = f"{key}~{n}"
        return k

    def _fact(self, key: str, v: float, owner: str | None, base: str | None = None) -> None:
        k = self._key(key)
        self.facts[k] = v
        if owner:
            self.owners[k] = {owner}
        if base:
            self.bases[k] = base

    def value(self, key: str, v: float | None, *, signed: bool = False,
              owner: str | None = None) -> str:
        """A value in the metric's unit: whole numbers from 100 up, else two decimals; a
        percent metric in percentage points. ``owner``: the name the number belongs to."""
        if v is None:
            return "no data"
        self._fact(key, float(v), owner)
        if not self.scope.additive:
            text = f"{abs(v):,.1f}"
            sign = ("+" if v > 0 else "-" if v < 0 else "") if signed else ("-" if v < 0 else "")
            return f"{sign}{text}" + (" points" if signed else "%")
        text = f"{abs(v):,.0f}" if abs(v) >= 100 or float(v).is_integer() else f"{abs(v):,.2f}"
        sign = ("+" if v > 0 else "-" if v < 0 else "") if signed else ("-" if v < 0 else "")
        return sign + text

    def pct(self, key: str, v: float | None, *, signed: bool = True,
            owner: str | None = None, base: str | None = None) -> str:
        """A percent already in percent units (63.9 means 63.9%). ``base`` for a share: "whole"
        (of the scope's change) or the mover whose own change it is a share of."""
        if v is None:
            return ""
        self._fact(key, float(round(v, 1)), owner, base)
        sign = ("+" if v > 0 else "-" if v < 0 else "") if signed else ""
        return f"{sign}{abs(v):.1f}%"

    def units(self, key: str, v: float) -> str:
        """A count in whole units ("9,662"; a forecast, a number of documents), kept as a
        fact; never in the metric's unit (a percent metric would print "%")."""
        self._fact(key, float(v), None)
        return f"{v:,.0f}"

    def level(self, key: str, v: float) -> str:
        """A band's coverage level as people write it ("80%"), kept as a fact."""
        self._fact(key, float(v), None)
        return f"{v:g}%"

    def add(self, text: str) -> None:
        self.lines.append(text)

    def name(self, *names: str | None) -> None:
        self.names |= {n for n in names if n}

    def dates_of(self, owner: str, *dates: str | None) -> None:
        """Bind ``dates`` (as the line writes them) to ``owner``."""
        for d in dates:
            if d:
                self.date_owners.setdefault(d, set()).add(owner)

    def part(self, name: str, against: bool) -> None:
        """A part a mover line names; ``against``: it moved against the whole change."""
        self.members.add(name)
        if against:
            self.against.add(name)

    def member(self, key: str, m: Member, total_change: float | None,
               whole: float | None = None, inside: str | None = None) -> str:
        """"Reseller: 3,416,235 to 0, change -3,416,235, 102.8% of the fall". Inside a
        drill-down (``inside``), the share is of THAT mover's own change and says so ("79.5% of
        Reseller's fall"); one basis per share, never the whole change's share as well
        (``whole`` is kept for callers and not used)."""
        self.name(m.label, inside)
        text = (f"{m.label}: {self.value(key + '.a', m.a)} to {self.value(key + '.b', m.b)}, "
                f"change {self.value(key + '.change', m.change, signed=True, owner=m.label)}")
        if m.share is not None and m.change:
            if m.share > 0:
                pct = self.pct(key + '.share', 100 * m.share, signed=False, owner=m.label,
                               base=inside or "whole")
                text += (f", {pct} of {possessive(inside)} {direction(total_change)}" if inside
                         else f", {pct} of the {direction(total_change)}")
            else:
                text += ", moved the other way" + (f" inside {inside}" if inside else "")
        return text


def table_value(v: Any) -> Any:
    """A cell for the finding's table: money and units rounded for display."""
    if isinstance(v, float):
        return round(v, 2)
    return v
