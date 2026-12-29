"""The charts of three known shapes: two periods compared, a forecast, and a list of names."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.sales_chat.blocks.cells import (
    _col,
    _is_num,
    _num_or_none,
    _range_label,
    _text,
    human,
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


def _compare_chart(body: dict[str, Any], columns: list[str], rows: list[list[Any]],
                   measure: str | None) -> list[Any]:
    name = (body.get("metric") or {}).get("name")
    if not name or name not in columns or f"{name}_earlier" not in columns:
        return []
    at = {c: i for i, c in enumerate(columns)}
    numeric = {name, f"{name}_earlier", "change", "change_pct", "change_pts"}
    labels = [i for i, c in enumerate(columns) if c not in numeric]
    now_label = _range_label(body.get("time_range")) or "this period"
    before_label = _range_label((body.get("compare") or {}).get("second_range")) or "earlier period"
    if len(rows) == 1:
        row = rows[0]
        value = row[at[name]]
        if not _is_num(value):
            return []
        names = [str(row[i]) for i in labels if isinstance(row[i], str)]
        if not names:
            names = [str(v) for f in body.get("filters") or [] for v in f.get("values") or []]
        change = row[at["change_pts"]] if "change_pts" in at else (
            row[at["change"]] if "change" in at else None)
        note = f"{now_label} vs {before_label}"
        if "change_pts" in at:
            note += "; change in percentage points"
        return [Tile(label=", ".join(names) or measure or human(name), value=value,
                     measure=measure, earlier=_num_or_none(row[at[f"{name}_earlier"]]),
                     change=_num_or_none(change),
                     change_pct=_num_or_none(row[at["change_pct"]]) if "change_pct" in at else None,
                     note=note)]
    if len(labels) != 1:
        return []
    lab = labels[0]
    shown = rows[:MAX_BARS]
    return [Bars(title=f"{measure or human(name)} by {human(columns[lab])}",
                 category=human(columns[lab]), labels=[_text(r[lab]) for r in shown],
                 series=[Series(name=now_label, values=[_num_or_none(r[at[name]]) for r in shown]),
                         Series(name=before_label,
                                values=[_num_or_none(r[at[f"{name}_earlier"]]) for r in shown])],
                 change_pct=[_num_or_none(r[at["change_pct"]]) for r in shown]
                 if "change_pct" in at else None,
                 measure=measure, more=max(0, len(rows) - MAX_BARS))]


def _names(columns: list[str], rows: list[list[Any]], truncated: bool) -> list[Any]:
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


def _forecast_chart(body: dict[str, Any], columns: list[str], rows: list[list[Any]],
                    measure: str | None) -> list[Any] | None:
    """``get_forecast`` (p10, p50, p90 by period) for ONE series → ``Band``. ``forecast_vs_actual``
    (forecast_p50 and actual by period) → ``Line`` with the two. None: not a forecast shape;
    the generic rules decide."""
    at = {c: i for i, c in enumerate(columns)}
    if "period" not in at:
        return None
    series = {_text(r[at["series_id"]]) for r in rows} if "series_id" in at else {""}
    if len(series) != 1:
        return None
    sid = next(iter(series))
    x = [_text(r[at["period"]]) for r in rows]
    if {"p10", "p50", "p90"} <= set(at):
        low, high = _col(rows, at["p10"]), _col(rows, at["p90"])
        if not any(_is_num(v) for v in low + high):
            return None                          # no interval: fall back to the generic rules
        title = f"Forecast: {str(sid).replace('|', ' in ')}" if sid else "Forecast"   # "Bikes|Germany"
        return [Band(title=title, x_label="period", x=x,
                     value=[_num_or_none(v) for v in _col(rows, at["p50"])],
                     low=[_num_or_none(v) for v in low], high=[_num_or_none(v) for v in high],
                     measure=measure, interval=FORECAST_INTERVAL)]
    if {"forecast_p50", "actual"} <= set(at):
        return [Line(title=f"Forecast vs actual: {sid}" if sid else "Forecast vs actual",
                     x_label="period", x=x, measure=measure,
                     series=[Series(name="forecast (p50)",
                                    values=[_num_or_none(v) for v in _col(rows, at["forecast_p50"])]),
                             Series(name="actual",
                                    values=[_num_or_none(v) for v in _col(rows, at["actual"])])])]
    return None
