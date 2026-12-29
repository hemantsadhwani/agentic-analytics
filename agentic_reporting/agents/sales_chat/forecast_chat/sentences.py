"""Step 6 for the five known tools: code writes the sentence, each number beside what it means."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.sales_chat.chat import _fmt
from agentic_reporting.data.query import is_number


def row_sentence(columns: list[str], row: list[Any]) -> str:
    """One row, no model: "Forecast for Bikes, 2013-12: p10 490, p50 570, p90 655, ..."."""
    names = list(dict.fromkeys(str(v) for v in row if isinstance(v, str)))
    nums = [f"{c.replace('_', ' ')} {_fmt(v)}" for c, v in zip(columns, row, strict=True)
            if is_number(v)]
    lead = "Forecast for " if "p50" in columns else ""
    return f"{lead}{', '.join(names)}: {', '.join(nums)}."


MAX_ITEMS = 6           # items a code-written sentence names; the rest are in the table


def tool_sentence(columns: list[str], rows: list[list[Any]], resolved: dict[str, Any]
                  ) -> str | None:
    """The answer sentence for a table of one of the five known tools, written by code: each
    number next to what its row and column say it is. None: not a known tool's table (a tool
    the chat has not seen yet), so the model writes the sentence and the checker reads it.

    Found on 8 Dec 2026, live: Gemma gave a driver's value as the forecast ("projected at
    3749.67 units due to the recent level"), read counts as names ("wape_pct of 8.1 for series
    1"), and wrote three months as alternatives. Every number was a cell, so the checker passed
    them; the sentences were still wrong. The tool's contract says what each column means, so
    code writes the sentence and the model only picks the tool."""
    from forecasting.contracts import COLUMNS
    tool = next((name for name, cols in COLUMNS.items() if cols == list(columns)), None)
    if tool == "get_forecast":
        return row_sentence(columns, rows[0]) if len(rows) == 1 else months_sentence(columns, rows)
    if tool == "explain_forecast":
        return drivers_sentence(columns, rows, resolved)
    if tool == "forecast_vs_actual":
        return versus_sentence(columns, rows)
    if tool == "backtest_report":
        return accuracy_sentence(columns, rows)
    if tool == "list_series":
        return series_sentence(columns, rows)
    return None


def _series_label(series: str | None) -> str:
    """``total`` → all products; ``Bikes|Northwest`` → Bikes in Northwest."""
    if not series or series == "total":
        return "all products"
    cat, _, ter = series.partition("|")
    return f"{cat} in {ter}" if ter else cat


def _limited(items: list[str], sep: str = ", ") -> str:
    shown = sep.join(items[:MAX_ITEMS])
    return shown + (f"{sep.strip() or ','} and the rest are in the table" if len(items) > MAX_ITEMS
                    else "")


def drivers_sentence(columns: list[str], rows: list[list[Any]], resolved: dict[str, Any]) -> str:
    """"Drivers of the Bikes forecast for 2013-12, in units: recent level 593 (up), ..." in the
    tool's order (it lists the largest first)."""
    at = {c: i for i, c in enumerate(columns)}
    month = f" for {resolved['period']}" if resolved.get("period") else ""
    items = [f"{str(r[at['driver']]).replace('_', ' ')} {_fmt(r[at['contribution_units']])}"
             f" ({r[at['direction']]})" for r in rows]
    return (f"Drivers of the {_series_label(resolved.get('series_id'))} forecast{month}, in "
            f"units: {_limited(items)}. Together they make up the middle "
            "forecast (p50).")


def versus_sentence(columns: list[str], rows: list[list[Any]]) -> str:
    """"Forecast made one month ahead (p50) against actual units, Bikes: 2013-01 forecast 520,
    actual 490; ..." """
    at = {c: i for i, c in enumerate(columns)}
    series = list(dict.fromkeys(str(r[at["series_id"]]) for r in rows))
    items = [(f"{_series_label(str(r[at['series_id']]))} " if len(series) > 1 else "")
             + f"{r[at['period']]} forecast {_fmt(r[at['forecast_p50']])}, actual "
             f"{_fmt(r[at['actual']])}" for r in rows]
    who = f", {_series_label(series[0])}" if len(series) == 1 else ""
    return (f"Forecast made one month ahead (p50) against actual units sold{who}: "
            f"{_limited(items, '; ')}. These are backtest forecasts.")


def accuracy_sentence(columns: list[str], rows: list[list[Any]]) -> str:
    """"Backtest accuracy (WAPE, lower is better) of the champion model, lightgbm_global:
    8.1% at total level, 10.4% at category level, ..." """
    at = {c: i for i, c in enumerate(columns)}
    best = [r for r in rows if r[at["is_champion"]] == "yes"] or [
        next(r for r in rows if r[at["level"]] == lv)
        for lv in dict.fromkeys(r[at["level"]] for r in rows)]
    models = list(dict.fromkeys(str(r[at["model_name"]]) for r in best))
    who = (f"the champion model, {models[0]}" if len(models) == 1
           else "each level's champion model")
    items = [(f"{r[at['model_name']]} " if len(models) > 1 else "")
             + f"{_fmt(r[at['wape_pct']])}% at {str(r[at['level']]).replace('_', ' ')} level"
             for r in best]
    return (f"Backtest accuracy (WAPE, lower is better) of {who}: {_limited(items)}. The table "
            "has every model and measure.")


def series_sentence(columns: list[str], rows: list[list[Any]]) -> str:
    """"Series with a forecast: all products, Accessories, ... Too short to forecast: ..." """
    at = {c: i for i, c in enumerate(columns)}
    groups: dict[str, list[str]] = {}
    for r in rows:
        groups.setdefault(str(r[at["status"]]), []).append(_series_label(str(r[at["series_id"]])))
    parts = [("Series with a forecast" if st == "ok" else
              "Too short to forecast" if st == "too_short" else f"Status {st}")
             + f": {_limited(names)}" for st, names in groups.items()]
    return ". ".join(parts) + "."


def months_sentence(columns: list[str], rows: list[list[Any]]) -> str:
    """Forecasts over several months (or several series), no model: each p50 tied to its
    month, in the rows' order, never a sum or an average.

        Expected units sold for Bikes (p50, the middle forecast): 570 in 2013-12, 540 in
        2014-01 and 590 in 2014-02. The table shows the low-to-high range (p10 to p90).

    Found on 8 Dec 2026, live: Gemma wrote "projected to be 17180, 19408, or 22914" for next
    quarter. Every number passed the checker, yet three months read as three alternatives.
    Code knows which number belongs to which month, so code writes this sentence."""
    at = {c: i for i, c in enumerate(columns)}

    def label(r: list[Any]) -> str:
        cat = r[at["category"]] if "category" in at else None
        ter = r[at["territory"]] if "territory" in at else None
        return f"{cat or 'all products'}{f' in {ter}' if ter else ''}"

    def joined(parts: list[str]) -> str:
        return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"

    def value(r: list[Any]) -> str:
        v = r[at["p50"]]
        return _fmt(v) if is_number(v) else "no forecast"

    series = list(dict.fromkeys(label(r) for r in rows))
    periods = list(dict.fromkeys(str(r[at["period"]]) for r in rows))
    lead = "Expected units sold"
    middle = "(p50, the middle forecast)"
    if len(series) == 1:
        body = (f"{lead} for {series[0]} {middle}: "
                + joined([f"{value(r)} in {r[at['period']]}" for r in rows]))
        mids = {r[at["p50"]] for r in rows}
        if len(rows) > 1 and len(mids) == 1 and all(is_number(m) for m in mids):
            # Bikes in Germany: 256, 256, 256 looked like a fault on the chart (9 Dec 2026).
            body += (". The middle forecast is flat: the model found no trend or season it "
                     "could rely on, so it carries one level forward; the range shows the spread")
    elif len(periods) == 1:
        body = (f"{lead} in {periods[0]} {middle}: "
                + joined([f"{label(r)} {value(r)}" for r in rows]))
    else:
        body = f"{lead} {middle}: " + "; ".join(
            f"{name}: " + joined([f"{value(r)} in {r[at['period']]}" for r in rows
                                  if label(r) == name]) for name in series)
    return body + ". The table shows the low-to-high range (p10 to p90)."
