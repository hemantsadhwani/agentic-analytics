"""Does either period run past (or before) the data of one of its sources? No model.

    c = check(scope, nov_2013, dec_2013, db)
    c.incomplete       # True: reseller data ends on 2013-11-29
    c.complete_filter  # FactSales.Channel = Internet: the source complete in both periods

The per-source last dates are the product's own (``chat.last_dates``: one per value of the
dataset's ``complete_by`` column, ``specs/metrics.yaml``), and the notes use the product's own
wording (``chat.completeness_notes``), so an investigation and a chat answer say the same
thing about the same month. First dates are read the same way.

A comparison across a period that runs past a source's last date compares a combined month
with a month that has one source missing: ``cuts.like_for_like`` reruns a cut on only the
sources complete in both periods.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from agentic_reporting.agents.investigation.dims import catalogue
from agentic_reporting.agents.investigation.plan import Completeness, Period, Scope, ScopeFilter
from agentic_reporting.agents.sales_chat.timeframe import TimeRange
from agentic_reporting.data.query import run_query
from agentic_reporting.data.schema_graph import DEFAULT_METRICS


def _dataset(g: Any, table: str) -> dict[str, Any] | None:
    return next((d for d in g.graph.get("datasets", []) if d["name"] == table
                 and d["complete_by"]), None)


def first_dates(db: str | Path, column: str, g: Any) -> dict[str, date]:
    """The first date in ``column``, per source, like ``chat.last_dates``."""
    t, c = column.split(".", 1)
    ds = _dataset(g, t)
    by = f'"{ds["complete_by"]}"' if ds else "''"
    rows = run_query(db, f'SELECT {by}, MIN("{c}") FROM "{t}" GROUP BY 1').rows
    return {str(k): date.fromisoformat(str(v)[:10]) for k, v in rows if v}


def _label(column: str) -> str:
    return next((d.label for d in catalogue() if d.column == column),
                column.split(".", 1)[1].lower())


def check(s: Scope, period_a: Period, period_b: Period, db: str | Path,
          metrics_path: str | Path = DEFAULT_METRICS) -> Completeness:
    """Which sources each period lacks data for, in the product's words, and the filter to
    the sources complete in both periods."""
    from agentic_reporting.agents.sales_chat.chat import completeness_notes, knowledge, last_dates
    g, _ = knowledge(db, metrics_path)
    node = g.nodes[f"metric:{s.metric}"]
    col = node.get("time_column")
    if not col:
        return Completeness()
    last = last_dates(db, col, g)
    first = first_dates(db, col, g)
    ds = _dataset(g, node["table"])
    by_col = f"{ds['name']}.{ds['complete_by']}" if ds else None
    for f in s.filters:                       # a filter on the source keeps those sources
        if by_col and f.column == by_col:
            last = {k: v for k, v in last.items() if k in f.values}
            first = {k: v for k, v in first.items() if k in f.values}
    periods = (period_a, period_b)

    def complete(k: str, p: Period) -> bool:
        return (k in first and k in last and first[k].isoformat() <= p.start
                and p.end <= last[k].isoformat())

    if all(complete(k, p) for k in last for p in periods):
        return Completeness()
    past = [TimeRange(p.start, p.end, p.label, "investigation period") for p in periods
            if any(p.end > d.isoformat() for d in last.values())]
    notes = completeness_notes(last, past)
    if len(set(last.values())) < 2:          # one source: the product writes no note for it
        notes += [f"{p.label} runs past {d}: the data ends on {d}"
                  for p in past for d in last.values()]
    notes += [f"{p.label} starts before {d}: {(k or 'the').lower()} data starts on {d}"
              for p in periods for k, d in sorted(first.items()) if p.start < d.isoformat()]
    ok = [k for k in sorted(last) if all(complete(k, p) for p in periods)]
    flt = (ScopeFilter(column=by_col, label=_label(by_col), values=ok)
           if by_col and ok else None)
    return Completeness(notes=notes, incomplete=True, complete_filter=flt)
