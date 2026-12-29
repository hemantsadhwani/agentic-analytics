"""The numbers of an investigation: one metric, two periods, split by one cut. No model.

    cut = run_cut(scope, "channel", Periods(a=nov_2013, b=dec_2013), db)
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
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentic_reporting.agents.investigation.dims import allowed, by_name
from agentic_reporting.agents.investigation.plan import (
    Cut,
    Member,
    Period,
    Periods,
    Scope,
    ScopeFilter,
    Within,
)
from agentic_reporting.agents.sales_chat.read_request import Filter, ReadRequest
from agentic_reporting.agents.sales_chat.sql_writer import SQLRefused
from agentic_reporting.data.query import is_number
from agentic_reporting.data.schema_graph import DEFAULT_METRICS

TOP = 8
NO_LABEL = "(none)"         # a member whose label is NULL in the warehouse
# A value that stands for a missing one, in small letters. The sample data writes "NA" (no colour, no region).
NO_NAME = frozenset({NO_LABEL, "", "na", "n/a", "none", "null", "unknown"})
CENT = 0.005                # the largest rounding error of one ROUND(..., 2) value


class Refused(Exception):
    """A cut that cannot be run as asked (unknown or disallowed cut, a refused query)."""


def has_name(label: str) -> bool:
    """False for a part that a sentence cannot name, because its value is missing in the data."""
    return label.strip().lower() not in NO_NAME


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


def query(s: Scope, column: str | None, period: Period, db: str | Path,
          metrics_path: str | Path = DEFAULT_METRICS) -> tuple[str, list[list[Any]], bool]:
    """One governed query, compiled by code: (sql, rows, truncated). Grouped by ``column``
    when given; always restricted to ``period`` and the scope's filters. Raises ``SQLRefused``."""
    from agentic_reporting.agents.sales_chat.chat import knowledge
    from agentic_reporting.agents.sales_chat.reader import to_link
    from agentic_reporting.agents.sales_chat.sql_compile import compile_and_execute
    g, idx = knowledge(db, metrics_path)
    req = ReadRequest(status="answer", metric=s.metric, group_by=[column] if column else [],
                      filters=[Filter(column=f.column, phrase=f.values[0] if f.values else "")
                               for f in s.filters])
    lr, _ = to_link("", req, g, idx)      # tables and joins: link's own rules
    if lr.unreachable or not lr.tables:
        raise SQLRefused(f"no join path to {', '.join(lr.unreachable) or 'any table'}")
    lr.filters = [f.model_dump(include={"column", "label", "values", "phrases",
                                        "alternatives"}) for f in s.filters]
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
    scoped = s.model_copy(update={"filters": merge([*s.filters, *(filters or [])])})
    _, rows, _ = query(scoped, None, period, db, metrics_path)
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


@dataclass(frozen=True)
class CutOptions:
    """What narrows a cut beyond its scope: inside one member of another cut (the drill-down),
    how many members it shows, extra filters (``like_for_like`` passes the complete sources)."""
    within: Within | None = None
    top: int = TOP
    filters: tuple[ScopeFilter, ...] = ()
    metrics_path: str | Path = DEFAULT_METRICS


@dataclass(frozen=True)
class _CutQuery:
    """The queries of one cut: the scope with every filter applied, the column it splits by
    (None: the total only), the two periods, and where to read."""
    scope: Scope
    column: str | None
    periods: Periods
    db: str | Path
    metrics_path: str | Path


@dataclass
class _CutRows:
    """What a cut is computed from: the total's rows in both periods, and the grouped rows
    when the cut splits (None when it does not)."""
    total_a: list[list[Any]]
    total_b: list[list[Any]]
    grouped_a: list[list[Any]] | None = None
    grouped_b: list[list[Any]] | None = None
    truncated: bool = False

    def no_data(self) -> bool:
        """No number in either period's total."""
        return all(not is_number(r[0]) for r in [*self.total_a, *self.total_b])


def run_cut(s: Scope, dimension: str | None, periods: Periods, db: str | Path,
            options: CutOptions | None = None) -> Cut:
    """``s`` in the two ``periods``, split by the cut ``dimension`` (None: the total only).

    ``options.within`` runs the cut inside one member of another cut (the drill-down);
    ``options.filters`` adds restrictions on top of the scope."""
    options = options or CutOptions()
    try:
        d = by_name(dimension) if dimension else None
    except KeyError:
        return Cut(dimension=dimension, within=options.within, status="refused",
                   note=f"{dimension!r} is not a cut in specs/investigate.yaml")
    cut = Cut(dimension=dimension, dimension_label=d.label if d else None, within=options.within)
    try:
        filters = _cut_filters(s, db, options)
        if any(not f.values for f in filters):
            cut.status, cut.note = "empty", "the filters leave no value to read"
            return cut
        scoped = s.model_copy(update={"filters": filters})
        if d is not None:
            _refuse_unless_allowed(scoped, d.name, db, options.metrics_path)
        rows = _read_rows(_CutQuery(scoped, d.column if d else None, periods, db,
                                    options.metrics_path), cut)
    except (Refused, SQLRefused) as e:
        cut.status, cut.note = "refused", str(e)
        return cut
    return _finish_cut(cut, s, rows, options.top)


def _cut_filters(s: Scope, db: str | Path, options: CutOptions) -> list[ScopeFilter]:
    """The scope's filters, the extra filters and the drill-down's member, merged per column."""
    filters = merge([*s.filters, *options.filters])
    if options.within is not None:
        filters = merge([*filters, _within_filter(options.within, s, db, options.metrics_path)])
    return filters


def _refuse_unless_allowed(scoped: Scope, dimension: str, db: str | Path,
                           metrics_path: str | Path) -> None:
    """Raise ``Refused`` when the cut cannot split this scope."""
    if dimension not in allowed(scoped, db, metrics_path=metrics_path):
        raise Refused(f"cut {dimension!r} cannot be used for {scoped.metric} in this scope "
                      "(not reachable from the metric, or already fixed to one value)")


def _read_rows(q: _CutQuery, cut: Cut) -> _CutRows:
    """Run the cut's queries: the totals, then the grouped rows. The SQL shown is written onto
    ``cut`` as each query runs (the grouped queries' replace the totals')."""
    cut.sql_a, total_a, _ = query(q.scope, None, q.periods.a, q.db, q.metrics_path)
    cut.sql_b, total_b, _ = query(q.scope, None, q.periods.b, q.db, q.metrics_path)
    rows = _CutRows(total_a, total_b)
    if q.column is None:
        return rows
    sql_a, rows.grouped_a, truncated_a = query(q.scope, q.column, q.periods.a, q.db,
                                               q.metrics_path)
    sql_b, rows.grouped_b, truncated_b = query(q.scope, q.column, q.periods.b, q.db,
                                               q.metrics_path)
    rows.truncated = truncated_a or truncated_b
    cut.sql_a, cut.sql_b = sql_a, sql_b
    return rows


def _finish_cut(cut: Cut, s: Scope, rows: _CutRows, top: int) -> Cut:
    """The totals and their change; then the members, when the cut splits."""
    additive = s.additive
    cut.total_a = _num(rows.total_a[0][0] if rows.total_a else None, additive)
    cut.total_b = _num(rows.total_b[0][0] if rows.total_b else None, additive)
    cut.change = _diff(cut.total_a, cut.total_b)
    cut.change_pct = _pct(cut.change, cut.total_a) if additive else None
    if rows.grouped_a is None or rows.grouped_b is None:
        if rows.no_data():
            cut.status, cut.note = "empty", "no rows in either period"
        return cut
    members = _members(rows.grouped_a, rows.grouped_b, additive)
    if rows.no_data() and not members:
        cut.status, cut.note = "empty", "no rows in either period"
        return cut
    if rows.truncated:
        cut.status, cut.note = "inconsistent", "too many members to read in full"
        return cut
    if not additive:
        return _ratio_split(cut, s, members, top)
    return _additive_split(cut, s, members, top)


def _ratio_split(cut: Cut, s: Scope, members: list[Member], top: int) -> Cut:
    """A percent metric: the top members by size of change, with no shares and no sum."""
    cut.members = _rank(members)[:top]
    cut.note = (f"{s.metric_label} is a percent: it cannot be split into shares of the "
                f"change, so the members carry no share and are not summed. The change is "
                f"in percentage points. Showing {len(cut.members)} of {len(members)} by "
                "size of change.")
    return cut


def _additive_split(cut: Cut, s: Scope, members: list[Member], top: int) -> Cut:
    """The sum check, then each member's share of the change, the top members and the others."""
    ok, sums = _adds_up(members, cut.total_a or 0, cut.total_b or 0)
    if not ok:
        cut.status = "inconsistent"
        cut.note = _not_adding_up_note(s, cut.dimension_label, sums)
        return cut
    for m in members:
        m.share = m.change / cut.change if m.change is not None and cut.change else None
    cut.members, cut.others = _fold(_rank(members), top, cut.change)
    if not cut.change:
        cut.note = "the total did not change, so no member has a share of the change"
    return cut


def _not_adding_up_note(s: Scope, label: str | None, sums: str) -> str:
    """Why a cut's members do not add up to its total, in one plain line."""
    if s.aggregation == "distinct_count":
        why = (f"{s.metric_label} counts distinct orders, and one order can sit in more than "
               f"one {label}.")
    else:
        why = "The cut is not used."
    return f"The {label} members do not add up to the total ({sums}). " + why


def like_for_like(s: Scope, dimension: str | None, periods: Periods, db: str | Path,
                  completeness: Any) -> Cut:
    """``run_cut`` again, on only the sources complete in both periods (``completeness``
    from ``completeness.check``). Refused when no source is complete in both."""
    f = completeness.complete_filter
    if f is None:
        return Cut(dimension=dimension, status="refused",
                   note="no source is complete in both periods, so there is no like-for-like "
                        "comparison")
    cut = run_cut(s, dimension, periods, db, CutOptions(filters=(f,)))
    cut.note = (f"like for like: {f.label} {', '.join(f.values)} only, the sources complete in "
                f"both periods. " + cut.note).strip()
    return cut
