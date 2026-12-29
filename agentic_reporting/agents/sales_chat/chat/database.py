"""What a database holds: its schema graph and value index, and the last day of its data."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from agentic_reporting.agents.sales_chat.timeframe import TimeRange
from agentic_reporting.data.query import run_query
from agentic_reporting.data.schema_graph import DEFAULT_METRICS, build_schema_graph
from agentic_reporting.data.values import ValueIndex, build_value_index

_CACHE: dict[tuple[str, float, str], tuple[Any, ValueIndex]] = {}


def knowledge(db: str | Path, metrics: str | Path = DEFAULT_METRICS) -> tuple[Any, ValueIndex]:
    """The schema graph and the value index of ``db``, built once for each version of the file."""
    p = Path(db).resolve()
    key = (str(p), p.stat().st_mtime, str(metrics))
    if key not in _CACHE:
        g = build_schema_graph(p, metrics)
        _CACHE[key] = (g, build_value_index(p, g))
    return _CACHE[key]


def _day_of(v: Any) -> date | None:
    """The day a stored date or time falls on; None when there is none."""
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def last_dates(db: str | Path, column: str, g: Any) -> dict[str, date]:
    """The last date in ``column``: one per value of the dataset's ``complete_by`` column
    (``{"Internet": ..., "Reseller": ...}``), or ``{"": ...}`` for a plain table."""
    t, c = column.split(".", 1)
    ds = next((d for d in g.graph.get("datasets", []) if d["name"] == t and d["complete_by"]),
              None)
    by = f'"{ds["complete_by"]}"' if ds else "''"
    rows = run_query(db, f'SELECT {by}, MAX("{c}") FROM "{t}" GROUP BY 1').rows
    return {str(k): d for k, v in rows if (d := _day_of(v))}


def complete_through(db: str | Path, column: str, g: Any) -> tuple[date | None, dict[str, date]]:
    """Complete through: the EARLIEST of the per-source last dates (ADR-0014)."""
    last = last_dates(db, column, g)
    return (min(last.values()) if last else None), last


def completeness_notes(last: dict[str, date], ranges: list[TimeRange]) -> list[str]:
    """Plain words when sources end on different days, and when a range runs past the end."""
    if len(set(last.values())) < 2:
        return []
    parts = sorted(last.items(), key=lambda kv: kv[1])
    anchor = parts[0][1]
    out = [f"{parts[0][0].lower()} data ends on {anchor}, "
           + ", ".join(f"{k.lower()} data on {d}" for k, d in parts[1:])
           + f"; combined numbers stop at {anchor}"]
    for tr in ranges:
        missing = [f"{k.lower()} data after {d}" for k, d in parts if d.isoformat() < tr.end]
        if missing:
            out.append(f"{tr.label} runs past {anchor}: it has no {', '.join(missing)}")
    return out
