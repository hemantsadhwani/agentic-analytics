"""The figures code works out from the returned rows: totals, shares, changes, the latest period.

Only for additive measures (sales, units, counts), never for a ratio or a percentage.
"""

from __future__ import annotations

import calendar
import re
from typing import Any

from agentic_reporting.agents.sales_chat.blocks.cells import human, is_plain_number
from agentic_reporting.agents.sales_chat.blocks.contract import MAX_SHARE, Kpi, Kpis, Number, Share

PERCENT_NAME = re.compile(r"(?:^|_)(?:pct|pts)$|pct$", re.I)


_RATIO = re.compile(r"pct|percent|%|ratio|rate|avg|average|mean|median|share|price|per ", re.I)


def additive(column: str, measure: str | None) -> bool:
    """A measure whose values may be summed: sales, units, counts. Not a ratio, a rate, an
    average, a price or a percentage (by the column name or the governed metric's label)."""
    return not (PERCENT_NAME.search(column) or _RATIO.search(human(column)) or
                (measure and _RATIO.search(measure)))


def rounded(v: float) -> Number:
    """Two decimals at most, and a whole number without a decimal point."""
    r = round(v, 2)
    return int(r) if float(r).is_integer() else r


def share_pct(part: float, whole: float) -> Number | None:
    """``part`` as a percentage of ``whole``, to one decimal; None when the whole is 0."""
    return round(part / whole * 100, 1) if whole else None


def percent_change(now: float, before: float) -> Number | None:
    """The change on ``before`` in percent, to one decimal; None when there was nothing before."""
    return round((now - before) / abs(before) * 100, 1) if before else None


def total_of(values: list[Any]) -> Number:
    """The sum of the numbers in ``values``; anything else is skipped."""
    return rounded(sum(v for v in values if is_plain_number(v)))


def _top(labels: list[str], values: list[Number]) -> tuple[str, Number]:
    i = max(range(len(values)), key=lambda k: values[k])
    return labels[i], values[i]


def kpis_for_items(category: str, labels: list[str], values: list[Number],
                   measure: str | None) -> Kpis:
    """One measure over items: the total, the top item and its share, how many items."""
    total = total_of(values)
    name, top = _top(labels, values)
    share = share_pct(top, total)
    low_name, low = min(zip(labels, values, strict=False), key=lambda p: p[1])
    items = [Kpi(label="Total", value=total, note=f"across {len(values)} items"),
             Kpi(label=f"Top: {name}", value=top,
                 note=f"{share}% of the total" if share is not None else None),
             Kpi(label=f"Smallest: {low_name}", value=low,
                 note=f"{share_pct(low, total)}% of the total" if total else None)]
    return Kpis(items=items, measure=measure)


def period_end(label: str) -> str | None:
    """The last day of a period label: 2013 → 2013-12-31, 2013-02 → 2013-02-28, 2013-Q3 →
    2013-09-30, 2013-05-17 → itself. None: not a period label."""
    m = re.match(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?|-Q([1-4]))?$", label)
    if not m:
        return None
    year, month, day, q = m.groups()
    if day:
        return label
    if q:
        month = str(int(q) * 3)
    if not month:
        return f"{year}-12-31"
    last = calendar.monthrange(int(year), int(month))[1]
    return f"{year}-{int(month):02d}-{last:02d}"


def partial_periods(x: list[str], as_of: str | None) -> list[str]:
    """The periods that end after the data does: a month the data stops inside of is not a
    month's sales, so the chart marks it instead of drawing it as a collapse."""
    return [xi for xi in x if as_of and (period_end(xi) or "") > as_of]


def kpis_for_series(x: list[str], values: list[Number | None], measure: str | None,
                    summable: bool, as_of: str | None = None) -> Kpis | None:
    """One measure over time: the total over the span (summable measures only), the latest
    COMPLETE period and its change on the complete one before, the peak. A period that ends
    after the data does (``as_of``, the answer's ``data_as_of``) is partial: comparing it with
    a whole period would read as a collapse, so the tile skips it and says so."""
    points = [(xi, v) for xi, v in zip(x, values, strict=False) if is_plain_number(v)]
    if len(points) < 2:
        return None
    items: list[Kpi] = []
    if summable:
        items.append(Kpi(label="Total", value=total_of([v for _, v in points]),
                         note=f"{points[0][0]} to {points[-1][0]}"))
    whole = [p for p in points if not as_of or (period_end(p[0]) or "") <= as_of]
    partial = [p[0] for p in points if p not in whole]
    if len(whole) >= 2:
        (lx, lv), (px, pv) = whole[-1], whole[-2]
        note = f"vs {px}"
        if partial:
            note += f"; {', '.join(partial)} partial (data to {as_of})"
        items.append(Kpi(label=f"Latest full period ({lx})" if partial else f"Latest ({lx})",
                         value=lv, change_pct=percent_change(lv, pv), note=note))
    peak_x, peak_v = max(whole or points, key=lambda p: p[1])
    items.append(Kpi(label="Peak", value=peak_v, note=f"in {peak_x}"))
    return Kpis(items=items, measure=measure)


def share_block(title: str, labels: list[str], values: list[Any],
                measure: str | None) -> Share | None:
    """Each item's part of the total: 2+ items, every value a positive number; past
    ``MAX_SHARE`` the smallest fold into "Other"."""
    if len(values) < 2 or not all(is_plain_number(v) and v > 0 for v in values):
        return None
    pairs = sorted(zip(labels, values, strict=False), key=lambda p: -p[1])
    if len(pairs) > MAX_SHARE:
        rest = pairs[MAX_SHARE - 1:]
        pairs = pairs[:MAX_SHARE - 1] + [(f"Other ({len(rest)})", total_of([v for _, v in rest]))]
    total = total_of([v for _, v in pairs])
    return Share(title=title, labels=[p[0] for p in pairs], values=[p[1] for p in pairs],
                 pct=[share_pct(v, total) or 0 for _, v in pairs], total=total, measure=measure)
