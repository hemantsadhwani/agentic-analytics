"""The numbers of an investigation: one metric, two periods, split by one cut. No model.

    cut = run_cut(scope, "channel", nov_2013, dec_2013, db)
    cut.total_a, cut.total_b, cut.change          # 5,197,154.9 → 1,874,360.3: -3,322,794.6
    cut.members[0]                                # Reseller: -3,416,234.9, share 1.028

How, and why this way (a spike, Dec 2026: a model-written join was wrong and passed every
guard; and the product's two-period compare keys its rows to period 1, so a member missing in
period 1 is dropped):

1. **SQL by code.** Each query is a ``ReadRequest`` built in code, turned into a link by the
   reader's own ``to_link`` (the joins come from ``link``), with the filters and the date range
   set on it, then compiled and run by ``sql_compile.compile_and_execute``: ``validate_sql``,
   every filter value and both dates required in the SQL, read-only, linked tables only.
2. **Each period separately**, and the total with its own un-grouped query.
3. **A full outer join in code** on the member label: a member missing in one period counts
   0 there. Change, share of the total change, sorted by size of change; past the top N the
   members are folded into one ``others`` member, so the sum still holds.
4. **Sum check.** In each period the members must add up to the total (within the rounding
   of the governed expression). If not, the cut is ``inconsistent`` and carries no members:
   a distinct count of orders does not add up across product categories (one order has lines
   in several), and a wrong join would not add up either.

A ratio (a percent metric) never adds up: its members carry values and changes in points,
no shares, and no sum check.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from agentic_reporting.data import is_number
from agentic_reporting.investigate.dims import allowed, by_name
from agentic_reporting.investigate.plan import (
    Cut,
    Member,
    Period,
    Scope,
    ScopeFilter,
    Within,
)
from agentic_reporting.read_request import Filter, ReadRequest
from agentic_reporting.schema_graph import DEFAULT_METRICS
from agentic_reporting.sql_writer import SQLRefused

TOP = 8
NO_LABEL = "(none)"         # a member whose label is NULL in the warehouse
CENT = 0.005                # the largest rounding error of one ROUND(..., 2) value


class Refused(Exception):
    """A cut that cannot be run as asked (unknown or disallowed cut, a refused query)."""


def merge(filters: list[ScopeFilter]) -> list[ScopeFilter]:
    """One filter per column; two filters on one column keep the values both allow."""
    out: dict[str, ScopeFilter] = {}
    for f in filters:
        if f.column in out:
            have = out[f.column]
            keep = [v for v in have.values if v in f.values]
            out[f.column] = have.model_copy(update={"values": keep})
        else:
            out[f.column] = f.model_copy()
    return list(out.values())


def query(s: Scope, column: str | None, filters: list[ScopeFilter], period: Period,
          db: str | Path, metrics_path: str | Path = DEFAULT_METRICS
          ) -> tuple[str, list[list[Any]], bool]:
    """One governed query, compiled by code: (sql, rows, truncated). Grouped by ``column``
    when given; always restricted to ``period`` and ``filters``. Raises ``SQLRefused``."""
    from agentic_reporting.chat import knowledge
    from agentic_reporting.reader import to_link
    from agentic_reporting.sql_compile import compile_and_execute
    g, idx = knowledge(db, metrics_path)
    req = ReadRequest(status="answer", metric=s.metric, group_by=[column] if column else [],
                      filters=[Filter(column=f.column, phrase=f.values[0] if f.values else "")
                               for f in filters])
    lr, _ = to_link("", req, g, idx)      # tables and joins: link's own rules
    if lr.unreachable or not lr.tables:
        raise SQLRefused(f"no join path to {', '.join(lr.unreachable) or 'any table'}")
    lr.filters = [f.model_dump(include={"column", "label", "values", "phrases",
                                        "alternatives"}) for f in filters]
    col = lr.metric_definitions[s.metric]["time_column"]
    lr.time_range = {"start": period.start, "end": period.end, "phrase": period.label,
                     "rule": "investigation period", "column": col}
    try:
        written, result = compile_and_execute(lr, db)
    except sqlite3.DatabaseError as e:
        raise SQLRefused(f"compiled SQL failed in SQLite: {e}") from e
    return written.sql, result.rows, result.truncated


def value(s: Scope, period: Period, db: str | Path, filters: list[ScopeFilter] | None = None,
          metrics_path: str | Path = DEFAULT_METRICS) -> float | None:
    """The metric's one total for ``period`` under the scope (and ``filters``)."""
    _, rows, _ = query(s, None, merge([*s.filters, *(filters or [])]), period, db,
                       metrics_path)
    v = rows[0][0] if rows else None
    return v if is_number(v) else None


def _num(v: Any, additive: bool) -> float | None:
    return v if is_number(v) else (0 if additive else None)


def _pct(change: float | None, before: float | None) -> float | None:
    if change is None or not before:
        return None
    return 100.0 * change / abs(before)


def _diff(a: float | None, b: float | None) -> float | None:
    return round(b - a, 6) if a is not None and b is not None else None


def _within_filter(w: Within, s: Scope, db: str | Path, metrics_path: str | Path
                   ) -> ScopeFilter:
    if w.dimension not in allowed(s, db, metrics_path=metrics_path):
        raise Refused(f"cut {w.dimension!r} cannot be used for {s.metric} in this scope")
    d = by_name(w.dimension)
    return ScopeFilter(column=d.column, label=d.label, values=[w.member])


def _members(rows_a: list[list[Any]], rows_b: list[list[Any]], additive: bool
             ) -> list[Member]:
    """The full outer join, in code: every label of either period, 0 where it has no rows."""
    a = {(NO_LABEL if r[0] is None else str(r[0])): r[1] for r in rows_a}
    b = {(NO_LABEL if r[0] is None else str(r[0])): r[1] for r in rows_b}
    out = []
    for label in sorted(set(a) | set(b)):
        va, vb = _num(a.get(label), additive), _num(b.get(label), additive)
        out.append(Member(label=label, a=va, b=vb, change=_diff(va, vb)))
    return out


def _adds_up(members: list[Member], total_a: float, total_b: float) -> tuple[bool, str]:
    tol = CENT * (len(members) + 1) + 1e-6
    sa = sum(m.a or 0 for m in members)
    sb = sum(m.b or 0 for m in members)
    ok = abs(sa - total_a) <= tol and abs(sb - total_b) <= tol
    return ok, f"period A: members {sa:,.2f} vs total {total_a:,.2f}; period B: members " \
               f"{sb:,.2f} vs total {total_b:,.2f}"


def _rank(members: list[Member]) -> list[Member]:
    return sorted(members, key=lambda m: (-abs(m.change) if m.change is not None else 1,
                                          m.label))


def _fold(members: list[Member], top: int, total_change: float | None
          ) -> tuple[list[Member], Member | None]:
    """The top ``top`` members by size of change; the rest as one ``others`` member."""
    if len(members) <= top:
        return members, None
    rest = members[top:]
    a = round(sum(m.a or 0 for m in rest), 6)
    b = round(sum(m.b or 0 for m in rest), 6)
    ch = _diff(a, b)
    return members[:top], Member(label=f"{len(rest)} others", a=a, b=b, change=ch,
                                 share=ch / total_change if ch is not None and total_change
                                 else None)


def run_cut(s: Scope, dimension: str | None, period_a: Period, period_b: Period,
            db: str | Path, *, within: Within | None = None, top: int = TOP,
            filters: list[ScopeFilter] | None = None,
            metrics_path: str | Path = DEFAULT_METRICS) -> Cut:
    """``s`` in two periods, split by the cut ``dimension`` (None: the total only).

    ``within`` runs the cut inside one member of another cut (the drill-down). ``filters``
    adds restrictions on top of the scope (``like_for_like`` passes the complete sources)."""
    try:
        d = by_name(dimension) if dimension else None
    except KeyError:
        return Cut(dimension=dimension, within=within, status="refused",
                   note=f"{dimension!r} is not a cut in specs/investigate.yaml")
    cut = Cut(dimension=dimension, dimension_label=d.label if d else None, within=within)
    try:
        fs = merge([*s.filters, *(filters or [])])
        if within is not None:
            fs = merge([*fs, _within_filter(within, s, db, metrics_path)])
        if any(not f.values for f in fs):
            cut.status, cut.note = "empty", "the filters leave no value to read"
            return cut
        if d is not None and dimension not in allowed(s.model_copy(update={"filters": fs}), db,
                                                      metrics_path=metrics_path):
            raise Refused(f"cut {dimension!r} cannot be used for {s.metric} in this scope "
                          "(not reachable from the metric, or already fixed to one value)")
        cut.sql_a, ra, _ = query(s, None, fs, period_a, db, metrics_path)
        cut.sql_b, rb, _ = query(s, None, fs, period_b, db, metrics_path)
        grouped = None
        if d is not None:
            sql_a, ga, ta_ = query(s, d.column, fs, period_a, db, metrics_path)
            sql_b, gb, tb_ = query(s, d.column, fs, period_b, db, metrics_path)
            grouped = (ga, gb, ta_ or tb_)
            cut.sql_a, cut.sql_b = sql_a, sql_b
    except (Refused, SQLRefused) as e:
        cut.status, cut.note = "refused", str(e)
        return cut
    additive = s.additive
    ta = _num(ra[0][0] if ra else None, additive)
    tb = _num(rb[0][0] if rb else None, additive)
    cut.total_a, cut.total_b = ta, tb
    cut.change = _diff(ta, tb)
    cut.change_pct = _pct(cut.change, ta) if additive else None
    no_data = all(not is_number(r[0]) for r in [*ra, *rb])
    if grouped is None:
        if no_data:
            cut.status, cut.note = "empty", "no rows in either period"
        return cut
    ga, gb, truncated = grouped
    members = _members(ga, gb, additive)
    if no_data and not members:
        cut.status, cut.note = "empty", "no rows in either period"
        return cut
    if truncated:
        cut.status, cut.note = "inconsistent", "too many members to read in full"
        return cut
    if not additive:
        cut.members = _rank(members)[:top]
        cut.note = (f"{s.metric_label} is a percent: it cannot be split into shares of the "
                    f"change, so the members carry no share and are not summed. The change is "
                    f"in percentage points. Showing {len(cut.members)} of {len(members)} by "
                    "size of change.")
        return cut
    ok, sums = _adds_up(members, ta or 0, tb or 0)
    if not ok:
        cut.status = "inconsistent"
        cut.note = (f"The {d.label} members do not add up to the total ({sums}). "  # type: ignore[union-attr]
                    + (f"{s.metric_label} counts distinct orders, and one order can sit in more "
                       f"than one {d.label}." if s.aggregation == "distinct_count"  # type: ignore[union-attr]
                       else "The cut is not used."))
        return cut
    for m in members:
        m.share = m.change / cut.change if m.change is not None and cut.change else None
    cut.members, cut.others = _fold(_rank(members), top, cut.change)
    if not cut.change:
        cut.note = "the total did not change, so no member has a share of the change"
    return cut


def like_for_like(s: Scope, dimension: str | None, period_a: Period, period_b: Period,
                  db: str | Path, completeness: Any, **kw: Any) -> Cut:
    """``run_cut`` again, on only the sources complete in both periods (``completeness``
    from ``completeness.check``). Refused when no source is complete in both."""
    f = completeness.complete_filter
    if f is None:
        return Cut(dimension=dimension, status="refused",
                   note="no source is complete in both periods, so there is no like-for-like "
                        "comparison")
    cut = run_cut(s, dimension, period_a, period_b, db, filters=[f], **kw)
    cut.note = (f"like for like: {f.label} {', '.join(f.values)} only, the sources complete in "
                f"both periods. " + cut.note).strip()
    return cut
