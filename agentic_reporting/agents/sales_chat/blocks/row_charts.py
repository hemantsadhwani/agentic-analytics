"""The charts of an ordinary result: lines over time, bars over names, and a split by both."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agentic_reporting.agents.sales_chat.blocks.cells import _col, _is_num, _num_or_none, _text, human
from agentic_reporting.agents.sales_chat.blocks.contract import MAX_BARS, MAX_SERIES, Bars, Kpi, Line, Series
from agentic_reporting.agents.sales_chat.blocks.figures import (
    _pct,
    _round,
    _sum,
    additive,
    kpis_for_items,
    kpis_for_series,
    partial_periods,
    share_block,
)


@dataclass(frozen=True)
class ChartContext:
    """What every chart of one answer shares: the governed measure, whether every row came back,
    and the data's last date (``data_as_of``)."""

    measure: str | None
    whole: bool
    as_of: str | None


@dataclass(frozen=True)
class SplitColumns:
    """The three columns a split chart reads: time, label (the item) and the measure's values."""

    time: int
    label: int
    value: int


def _split(columns: list[str], rows: list[list[Any]], picked: SplitColumns,
           context: ChartContext) -> list[Any]:
    """One measure by a time column AND one label column (e.g. sales by category by year):
    a line per item when there are 3+ periods, else grouped bars per period; then the
    headline figures and each item's share over the whole span."""
    t, lab, i = picked.time, picked.label, picked.value
    measure, as_of = context.measure, context.as_of
    summable = context.whole and additive(columns[i], measure)
    times = sorted({_text(r[t]) for r in rows})
    items_total: dict[str, float] = {}
    cell: dict[tuple[str, str], Any] = {}
    for r in rows:
        k, x, v = _text(r[lab]), _text(r[t]), r[i]
        cell[(k, x)] = v
        if _is_num(v):
            items_total[k] = items_total.get(k, 0) + v
    names = sorted(items_total, key=lambda k: -items_total[k])
    name = measure or human(columns[i])
    cat, tname = human(columns[lab]), human(columns[t])
    out: list[Any] = []
    if summable and len(times) >= 2:
        per_time = [_sum([cell.get((k, x)) for k in names]) for x in times]
        ks = kpis_for_series(times, per_time, measure, True, as_of)
        if ks:
            top, top_v = names[0], _round(items_total[names[0]])
            share = _pct(top_v, sum(per_time))
            ks.items = [k for k in ks.items if k.label != "Peak"] + [
                Kpi(label=f"Top {cat.lower()}", value=top,
                    note=f"{share}% of the total" if share is not None else None)]
            out.append(ks)
    if len(names) <= MAX_SERIES and len(times) >= 3:
        part = partial_periods(times, as_of)
        out.append(Line(title=f"{name} by {tname} and {cat}", x_label=tname, x=times,
                        measure=measure, partial_periods=part, data_to=as_of if part else None,
                        series=[Series(name=k, values=[_num_or_none(cell.get((k, x)))
                                                       for x in times]) for k in names]))
    elif len(names) <= MAX_BARS and len(times) <= MAX_SERIES:
        out.append(Bars(title=f"{name} by {cat} and {tname}", category=cat, labels=names,
                        series=[Series(name=x, values=[_num_or_none(cell.get((k, x)))
                                                       for k in names]) for x in times],
                        measure=measure))
    if summable:
        sh = share_block(f"Share of {name} by {cat}", names,
                         [_round(items_total[k]) for k in names], measure)
        if sh:
            out.append(sh)
    return out


def _time_lines(columns: list[str], rows: list[list[Any]], t: int, plain: list[int],
                context: ChartContext) -> list[Any]:
    """Measures over one time column: a line per measure, with headline figures for a single one."""
    if any(r[t] is None for r in rows):
        return []
    measure = context.measure
    single = len(plain) == 1
    head: list[Any] = []
    if single:
        ks = kpis_for_series([_text(r[t]) for r in rows], _col(rows, plain[0]), measure,
                             context.whole and additive(columns[plain[0]], measure), context.as_of)
        if ks:
            head.append(ks)
    xs = [_text(r[t]) for r in rows]
    part = partial_periods(xs, context.as_of)
    if single:
        title = f"{measure or human(columns[plain[0]])} by {human(columns[t])}"
    else:
        title = f"By {human(columns[t])}"
    return head + [Line(title=title,
                        x_label=human(columns[t]), x=xs, measure=measure, partial_periods=part,
                        data_to=context.as_of if part else None,
                        series=[Series(name=(measure or human(columns[i])) if single
                                       else human(columns[i]),
                                       values=[_num_or_none(v) for v in _col(rows, i)])
                                for i in plain])]


def _label_bars(columns: list[str], rows: list[list[Any]], lab: int, i: int,
                context: ChartContext) -> list[Any]:
    """One measure by one label column: bars largest first, with headline figures and shares."""
    measure = context.measure
    if all(_is_num(r[i]) for r in rows):     # largest first; the table keeps the query's order
        rows = sorted(rows, key=lambda r: -r[i])
    shown = rows[:MAX_BARS]
    name = measure or human(columns[i])
    cat = human(columns[lab])
    out: list[Any] = []
    all_labels, all_values = [_text(r[lab]) for r in rows], _col(rows, i)
    summable = context.whole and additive(columns[i], measure) and \
        all(_is_num(v) for v in all_values)
    if summable:
        out.append(kpis_for_items(cat, all_labels, all_values, measure))
    out.append(Bars(title=f"{name} by {cat}", category=cat,
                    labels=[_text(r[lab]) for r in shown],
                    series=[Series(name=name, values=[_num_or_none(r[i]) for r in shown])],
                    measure=measure, more=max(0, len(rows) - MAX_BARS)))
    if summable:
        sh = share_block(f"Share of {name} by {cat}", all_labels, all_values, measure)
        if sh:
            out.append(sh)
    return out
