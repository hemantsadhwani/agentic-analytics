"""Which promotions and data notes may be evidence for this scope and these two periods. Code decides."""

from __future__ import annotations

import re
import sqlite3
from datetime import date
from typing import Any

from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import Task

DOC_SOURCES = ("promotion", "data_note")
CHANNEL_OF_TABLE = {"FactResellerSales": "Reseller", "FactInternetSales": "Internet"}
PROMO_CHANNEL = {"Reseller": "Reseller", "Customer": "Internet"}
_ISO_RE = re.compile(r"\b(20\d\d)-(\d\d)(?:-\d\d)?\b")
_MONTHS = {m.lower(): i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August", "September",
     "October", "November", "December"], 1)}
_SHORT = {k[:3]: v for k, v in _MONTHS.items()}
_MONTH_YEAR_RE = re.compile(r"\b(?:\d{1,2}\s+)?(" + "|".join(
    sorted([*_MONTHS, *_SHORT], key=len, reverse=True)) + r")\.?\s+(20\d\d)\b", re.I)


def scope_channel(run: Run) -> str | None:
    """"Reseller" / "Internet" when the scope is one channel, else None."""
    from agentic_reporting.agents.sales_chat.chat import knowledge
    g, _ = knowledge(run.db)
    table = g.nodes[f"metric:{run.scope.metric}"]["table"]
    if table in CHANNEL_OF_TABLE:
        return CHANNEL_OF_TABLE[table]
    for f in run.scope.filters:
        if f.column.endswith(".Channel") and len(f.values) == 1:
            return f.values[0]
    return None


def promotion_rows(db: Any, names: list[str]) -> dict[str, dict[str, Any]]:
    """The warehouse rows of the named promotions (dates, type, category, discount)."""
    if not names:
        return {}
    conn = sqlite3.connect(f"file:{run_path(db)}?mode=ro", uri=True)
    try:
        q = ("SELECT EnglishPromotionName, EnglishPromotionType, EnglishPromotionCategory, "
             "DiscountPct, substr(StartDate, 1, 10), substr(EndDate, 1, 10) FROM DimPromotion "
             f"WHERE EnglishPromotionName IN ({','.join('?' * len(names))})")
        rows = conn.execute(q, names).fetchall()
    finally:
        conn.close()
    return {r[0]: {"name": r[0], "type": r[1], "category": r[2], "discount_pct": r[3],
                   "start": r[4], "end": r[5]} for r in rows}


def run_path(db: Any) -> str:
    """The database file as SQLite's address wants it: absolute, with forward slashes."""
    from pathlib import Path
    return Path(db).resolve().as_posix()


def promotion_counts(row: dict[str, Any], run: Run, channel: str | None) -> tuple[bool, str]:
    """A promotion counts when it overlaps period A or B AND began or ended within the two
    periods (a programme that ran through both says nothing about the change), is a real
    promotion (not "No Discount"), and is for the scope's channel. Code, from the row."""
    a, b = run.periods.a, run.periods.b
    s, e = row["start"], row["end"]
    if row["type"] == "No Discount":
        return False, "not a promotion"
    if PROMO_CHANNEL.get(row["category"]) not in (None, channel) and channel is not None:
        return False, f"for {row['category']} customers, not {channel}"
    overlaps = (s <= a.end and e >= a.start) or (s <= b.end and e >= b.start)
    if not overlaps:
        return False, "ran outside both periods"
    if not (a.start <= s <= b.end or a.start <= e <= b.end):
        return False, "ran through both periods unchanged"
    return True, ""


def note_months(text: str) -> set[str]:
    """The year-months a data note mentions ("29 Nov 2013", "2013-11-29", "December 2013")."""
    out = {f"{y}-{m}" for y, m in _ISO_RE.findall(text)}
    for m in _MONTH_YEAR_RE.finditer(text):
        key = m.group(1).lower()
        month = _MONTHS.get(key) or _SHORT.get(key[:3])
        out.add(f"{m.group(2)}-{month:02d}")
    return out


def note_counts(chunk: Any, run: Run, channel: str | None) -> bool:
    """A data note counts when it names a month of the two periods, and no other channel."""
    lo, hi = run.periods.a.start[:7], run.periods.b.end[:7]
    if not any(lo <= ym <= hi for ym in note_months(chunk.text + " " + chunk.title)):
        return False
    title = chunk.title.lower()
    named = {c for c in ("Reseller", "Internet") if c.lower() in title}
    return channel is None or not named or channel in named


def eligible(run: Run, task: Task) -> tuple[list[Any], dict[str, dict[str, Any]]]:
    """The promotions and data notes that may be evidence for this scope and these periods,
    found by code; with ``task.terms``, only those whose title names a term's first word."""
    docs = run.docs
    chunks = [c for c in docs.chunks if c.source in DOC_SOURCES]
    channel = scope_channel(run)
    promos = promotion_rows(run.db, [c.entities.get("DimPromotion.EnglishPromotionName", "")
                                     for c in chunks if c.source == "promotion"])
    out = []
    for c in chunks:
        if c.source == "promotion":
            row = promos.get(c.entities.get("DimPromotion.EnglishPromotionName", ""))
            if row is None or not promotion_counts(row, run, channel)[0]:
                continue
        elif not note_counts(c, run, channel):
            continue
        out.append(c)
    if task.terms:
        words = [t.split()[0].lower() for t in task.terms if t.split()]
        out = [c for c in out if any(re.search(rf"\b{re.escape(w)}", c.title.lower())
                                     for w in words)]

    def order(c: Any) -> tuple[int, int, str]:
        """Data notes first, then promotions, the shortest (most specific) first."""
        row = promos.get(c.entities.get("DimPromotion.EnglishPromotionName", ""))
        if row is None:
            return 0, 0, c.id
        days = (date.fromisoformat(row["end"]) - date.fromisoformat(row["start"])).days
        return 1, days, c.id
    return sorted(out, key=order), promos
