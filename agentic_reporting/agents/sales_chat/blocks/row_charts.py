"""The charts of an ordinary result: lines over time, bars over names, and a split by both."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agentic_reporting.agents.sales_chat.blocks.cells import (
    cell_text,
    column_values,
    human,
    is_plain_number,
    number_or_none,
    numbers_in,
)
from agentic_reporting.agents.sales_chat.blocks.contract import MAX_BARS, MAX_SERIES, Bars, Kpi, Line, Series
from agentic_reporting.agents.sales_chat.blocks.figures import (
    additive,
    kpis_for_items,
    kpis_for_series,
    partial_periods,
    rounded,
    share_block,
    share_pct,
    total_of,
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


@dataclass(frozen=True)
class SplitCells:
    """The rows of a split chart as a grid: its items (largest total first) by its periods."""

    names: list[str]
    times: list[str]
    totals: dict[str, float]                 # per item
    values: dict[tuple[str, str], Any]       # per item and period

    def over_time(self, name: str) -> list[Any]:
        """One item's value in each period."""
        return [self.values.get((name, time)) for time in self.times]

    def in_period(self, time: str) -> list[Any]:
        """Each item's value in one period."""
        return [self.values.get((name, time)) for name in self.names]


def _split_cells(rows: list[list[Any]], picked: SplitColumns) -> SplitCells:
    """The rows as a grid of items by periods."""
    totals: dict[str, float] = {}
    values: dict[tuple[str, str], Any] = {}
    for r in rows:
        name, value = cell_text(r[picked.label]), r[picked.value]
        values[(name, cell_text(r[picked.time]))] = value
        if is_plain_number(value):
            totals[name] = totals.get(name, 0) + value
    names = sorted(totals, key=lambda name: -totals[name])
    times = sorted({cell_text(r[picked.time]) for r in rows})
    return SplitCells(names, times, totals, values)


def split_chart(columns: list[str], rows: list[list[Any]], picked: SplitColumns,
                context: ChartContext) -> list[Any]:
    """One measure by a time column AND one label column (e.g. sales by category by year):
    a line per item when there are 3+ periods, else grouped bars per period; then the
    headline figures and each item's share over the whole span."""
    measure, as_of = context.measure, context.as_of
    cells = _split_cells(rows, picked)
    names, times = cells.names, cells.times
    summable = context.whole and additive(columns[picked.value], measure)
    name = measure or human(columns[picked.value])
    category, time_name = human(columns[picked.label]), human(columns[picked.time])
    out: list[Any] = []
    if summable and len(times) >= 2:
        out += _split_kpis(cells, category, context)
    if len(names) <= MAX_SERIES and len(times) >= 3:
        partial = partial_periods(times, as_of)
        out.append(Line(title=f"{name} by {time_name} and {category}", x_label=time_name, x=times,
                        measure=measure, partial_periods=partial, data_to=as_of if partial else None,
                        series=[Series(name=k, values=[number_or_none(v) for v in cells.over_time(k)])
                                for k in names]))
    elif len(names) <= MAX_BARS and len(times) <= MAX_SERIES:
        out.append(Bars(title=f"{name} by {category} and {time_name}", category=category, labels=names,
                        series=[Series(name=x, values=[number_or_none(v) for v in cells.in_period(x)])
                                for x in times],
                        measure=measure))
    if summable:
        share = share_block(f"Share of {name} by {category}", names,
                            [rounded(cells.totals[k]) for k in names], measure)
        if share:
            out.append(share)
    return out


def _split_kpis(cells: SplitCells, category: str, context: ChartContext) -> list[Any]:
    """The headline figures over all items, with the top item in place of the peak."""
    per_time = [total_of(cells.in_period(x)) for x in cells.times]
    kpis = kpis_for_series(cells.times, per_time, context.measure, True, context.as_of)
    if not kpis:
        return []
    top = cells.names[0]
    share = share_pct(rounded(cells.totals[top]), sum(per_time))
    kpis.items = [k for k in kpis.items if k.label != "Peak"] + [
        Kpi(label=f"Top {category.lower()}", value=top,
            note=f"{share}% of the total" if share is not None else None)]
    return [kpis]


def time_lines(columns: list[str], rows: list[list[Any]], t: int, plain: list[int],
               context: ChartContext) -> list[Any]:
    """Measures over one time column: a line per measure, with headline figures for a single one."""
    if any(r[t] is None for r in rows):
        return []
    measure = context.measure
    single = len(plain) == 1
    head: list[Any] = []
    if single:
        ks = kpis_for_series([cell_text(r[t]) for r in rows], column_values(rows, plain[0]), measure,
                             context.whole and additive(columns[plain[0]], measure), context.as_of)
        if ks:
            head.append(ks)
    xs = [cell_text(r[t]) for r in rows]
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
                                       values=numbers_in(rows, i))
                                for i in plain])]


def label_bars(columns: list[str], rows: list[list[Any]], lab: int, i: int,
               context: ChartContext) -> list[Any]:
    """One measure by one label column: bars largest first, with headline figures and shares."""
    measure = context.measure
    if all(is_plain_number(r[i]) for r in rows):     # largest first; the table keeps the query's order
        rows = sorted(rows, key=lambda r: -r[i])
    shown = rows[:MAX_BARS]
    name = measure or human(columns[i])
    cat = human(columns[lab])
    out: list[Any] = []
    all_labels, all_values = [cell_text(r[lab]) for r in rows], column_values(rows, i)
    summable = context.whole and additive(columns[i], measure) and \
        all(is_plain_number(v) for v in all_values)
    if summable:
        out.append(kpis_for_items(cat, all_labels, all_values, measure))
    out.append(Bars(title=f"{name} by {cat}", category=cat,
                    labels=[cell_text(r[lab]) for r in shown],
                    series=[Series(name=name, values=[number_or_none(r[i]) for r in shown])],
                    measure=measure, more=max(0, len(rows) - MAX_BARS)))
    if summable:
        sh = share_block(f"Share of {name} by {cat}", all_labels, all_values, measure)
        if sh:
            out.append(sh)
    return out
