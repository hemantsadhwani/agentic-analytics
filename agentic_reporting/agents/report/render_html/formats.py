"""Numbers, months and text as the page shows them."""

from __future__ import annotations

import html
import math
from typing import Any

from agentic_reporting.core.clock import add_months
from agentic_reporting.data.query import is_number

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August",
               "September", "October", "November", "December"]


def esc(v: Any) -> str:
    """Text made safe to write into HTML; None is empty."""
    return html.escape("" if v is None else str(v), quote=True)


def year_and_month(v: Any) -> tuple[int, int] | None:
    """``2013-11`` as (2013, 11); None for anything that is not written that way."""
    s = str(v)
    if len(s) == 7 and s[4] == "-" and s[:4].isdigit() and s[5:].isdigit():
        return int(s[:4]), int(s[5:])
    return None


def month_label(v: Any, long: bool = False) -> str:
    """``2013-11`` as "Nov 2013", or "November 2013" when ``long``; anything else as it is."""
    ym = year_and_month(v)
    if not ym:
        return str(v)
    y, m = ym
    return f"{MONTH_NAMES[m - 1]} {y}" if long else f"{MONTHS[m - 1]} {y}"


def shift_month(v: Any, months: int) -> str | None:
    """The month ``months`` later (or earlier, when negative); None when ``v`` is not a month."""
    return add_months(str(v), months) if year_and_month(v) else None


def compact(v: float, fmt: str) -> str:
    """Auto-compact: 1,284 / 12.9K / $4.2M. For tiles and axis ticks."""
    if fmt == "pct":
        return f"{v:.1f}%"
    if fmt == "pts":
        return f"{v:+.1f} pts"
    a = abs(v)
    if a == 0:
        return "$0" if fmt == "usd" else "0"
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= div and a >= 10_000:              # in full under 10,000: 2,267 not 2.27K
            s = f"{v / div:.2f}".rstrip("0").rstrip(".") if a < 10 * div else f"{v / div:.1f}".rstrip("0").rstrip(".")
            return f"{'$' if fmt == 'usd' else ''}{s}{suf}"
    s = f"{v:,.0f}" if fmt != "usd" or a >= 100 else f"{v:,.2f}"
    return f"{'$' if fmt == 'usd' else ''}{s}"


def full(v: Any, fmt: str) -> str:
    """The query value as written, with separators: for tables and tooltips."""
    if v is None:
        return "–"
    if not is_number(v):
        return str(v)
    if fmt == "usd":
        return f"${v:,.2f}"
    if fmt == "pct":
        return f"{v:,.1f}%"
    if fmt == "pts":
        return f"{v:+,.1f} pts"
    return f"{v:,}" if isinstance(v, int) else f"{v:,.2f}".rstrip("0").rstrip(".")


def column_format(col: str, default: str = "count") -> str:
    """How to write a column's numbers, from its name: points, percent, dollars, else ``default``."""
    c = col.lower()
    if c.endswith("_pts"):
        return "pts"
    if c.endswith("_pct") or c.endswith("_share"):
        return "pct"
    if any(w in c for w in ("sales", "revenue", "amount", "cost", "margin_usd", "price")):
        return "usd"
    return default


def nice_ticks(hi: float, n: int = 4) -> list[float]:
    """0 to a clean maximum in about ``n`` steps (1, 2, 2.5, 5 x 10^k)."""
    if hi <= 0:
        return [0.0, 1.0]
    raw = hi / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    top = math.ceil(hi / step) * step
    return [round(i * step, 10) for i in range(int(round(top / step)) + 1)]
