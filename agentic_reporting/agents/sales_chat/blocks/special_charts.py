"""The charts of three known shapes: two periods compared, a forecast, and a list of names."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.sales_chat.blocks.cells import (
    cell_text,
    human,
    is_plain_number,
    number_or_none,
    numbers_in,
    range_label,
)
from agentic_reporting.agents.sales_chat.blocks.contract import (
    MAX_BARS,
    Band,
    Bars,
    Kpi,
    Kpis,
    Line,
    NameGroup,
    Names,
    Series,
    Tile,
)

FORECAST_INTERVAL = "p10 to p90 (80% interval)"     # the forecast contract's interval columns


def compare_chart(body: dict[str, Any], columns: list[str], rows: list[list[Any]],
                  measure: str | None) -> list[Any]:
    """Two periods compared: a tile for one row; for names, two bars each, this period and the
    earlier one."""
    name = (body.get("metric") or {}).get("name")
    if not name or name not in columns or f"{name}_earlier" not in columns:
        return []
    at = {c: i for i, c in enumerate(columns)}
    numeric = {name, f"{name}_earlier", "change", "change_pct", "change_pts"}
    labels = [i for i, c in enumerate(columns) if c not in numeric]
    if len(rows) == 1:
        return _compare_tile(body, at, rows[0], labels, measure)
    if len(labels) != 1:
        return []
    now_label, before_label = _period_labels(body)
    category = human(columns[labels[0]])
    shown = rows[:MAX_BARS]
    return [Bars(title=f"{measure or human(name)} by {category}",
                 category=category, labels=[cell_text(r[labels[0]]) for r in shown],
                 series=[Series(name=now_label, values=[number_or_none(r[at[name]]) for r in shown]),
                         Series(name=before_label,
                                values=[number_or_none(r[at[f"{name}_earlier"]]) for r in shown])],
                 change_pct=[number_or_none(r[at["change_pct"]]) for r in shown]
                 if "change_pct" in at else None,
                 measure=measure, more=max(0, len(rows) - MAX_BARS))]


def _period_labels(body: dict[str, Any]) -> tuple[str, str]:
    """The two periods in words: the one asked about, then the earlier one."""
    return (range_label(body.get("time_range")) or "this period",
            range_label((body.get("compare") or {}).get("second_range")) or "earlier period")


def _compare_tile(body: dict[str, Any], at: dict[str, int], row: list[Any], labels: list[int],
                  measure: str | None) -> list[Any]:
    """One row compared: its number, the earlier number and the change. ``at``: column → position."""
    name = body["metric"]["name"]
    value = row[at[name]]
    if not is_plain_number(value):
        return []
    names = [str(row[i]) for i in labels if isinstance(row[i], str)]
    if not names:
        names = [str(v) for f in body.get("filters") or [] for v in f.get("values") or []]
    note = " vs ".join(_period_labels(body))
    if "change_pts" in at:
        note += "; change in percentage points"
    change = row[at["change_pts"]] if "change_pts" in at else (
        row[at["change"]] if "change" in at else None)
    return [Tile(label=", ".join(names) or measure or human(name), value=value,
                 measure=measure, earlier=number_or_none(row[at[f"{name}_earlier"]]),
                 change=number_or_none(change),
                 change_pct=number_or_none(row[at["change_pct"]]) if "change_pct" in at else None,
                 note=note)]


def name_lists(columns: list[str], rows: list[list[Any]], truncated: bool) -> list[Any]:
    """Text-only rows → ``Names``: one column is one list; two columns, the first repeating,
    are groups (parent, name). Counts are code's (``Kpis``), and only for every row returned."""
    if len(rows) < 2 or any(not isinstance(v, str) for r in rows for v in r if v is not None):
        return []
    from agentic_reporting.agents.sales_chat.graph_chat import _plurals
    columns = [c.split(".")[-1].capitalize() if "." in c else c for c in columns]   # "s.name"
    if len(columns) == 1:
        items = [str(r[0]) for r in rows if r[0] is not None]
        return [Names(title=f"{human(columns[0])} ({len(items)})" if not truncated
                      else human(columns[0]), item_label=human(columns[0]),
                      groups=[NameGroup(items=items)])]
    if len(columns) != 2:
        return []
    groups: dict[str, list[str]] = {}
    for parent, name in rows:
        groups.setdefault(str(parent), []).append(str(name))
    if len(groups) == len(rows):
        return []
    out: list[Any] = []
    if not truncated:
        out.append(Kpis(items=[Kpi(label=_plurals(human(columns[1])), value=len(rows)),
                               Kpi(label=_plurals(human(columns[0])), value=len(groups))]))
    out.append(Names(title=f"{human(columns[1])} by {human(columns[0]).lower()}",
                     item_label=human(columns[1]), group_label=human(columns[0]),
                     groups=[NameGroup(label=k, items=v) for k, v in groups.items()]))
    return out


def forecast_chart(body: dict[str, Any], columns: list[str], rows: list[list[Any]],
                   measure: str | None) -> list[Any] | None:
    """``get_forecast`` (p10, p50, p90 by period) for ONE series → ``Band``. ``forecast_vs_actual``
    (forecast_p50 and actual by period) → ``Line`` with the two. None: not a forecast shape;
    the generic rules decide."""
    at = {c: i for i, c in enumerate(columns)}
    if "period" not in at:
        return None
    series = {cell_text(r[at["series_id"]]) for r in rows} if "series_id" in at else {""}
    if len(series) != 1:
        return None
    sid = next(iter(series))
    x = [cell_text(r[at["period"]]) for r in rows]
    if {"p10", "p50", "p90"} <= set(at):
        low, high = numbers_in(rows, at["p10"]), numbers_in(rows, at["p90"])
        if all(v is None for v in low + high):
            return None                          # no interval: fall back to the generic rules
        title = f"Forecast: {str(sid).replace('|', ' in ')}" if sid else "Forecast"   # "Bikes|Germany"
        return [Band(title=title, x_label="period", x=x,
                     value=numbers_in(rows, at["p50"]), low=low, high=high,
                     measure=measure, interval=FORECAST_INTERVAL)]
    if {"forecast_p50", "actual"} <= set(at):
        return [Line(title=f"Forecast vs actual: {sid}" if sid else "Forecast vs actual",
                     x_label="period", x=x, measure=measure,
                     series=[Series(name="forecast (p50)",
                                    values=numbers_in(rows, at["forecast_p50"])),
                             Series(name="actual", values=numbers_in(rows, at["actual"]))])]
    return None
