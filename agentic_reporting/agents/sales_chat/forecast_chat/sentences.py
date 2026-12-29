"""Step 6 for the five known tools: code writes the sentence, each number beside what it means."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agentic_reporting.agents.sales_chat.chat.code_sentences import format_value
from agentic_reporting.core.text import join_with_and
from agentic_reporting.data.query import is_number


def row_sentence(columns: list[str], row: list[Any]) -> str:
    """One row, no model: "Forecast for Bikes, 2013-12: p10 490, p50 570, p90 655, ..."."""
    names = list(dict.fromkeys(str(v) for v in row if isinstance(v, str)))
    nums = [f"{c.replace('_', ' ')} {format_value(v)}" for c, v in zip(columns, row, strict=True)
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
    """The first items; when there are more, the words that send the reader to the table."""
    shown = sep.join(items[:MAX_ITEMS])
    return shown + (f"{sep.strip() or ','} and the rest are in the table" if len(items) > MAX_ITEMS
                    else "")


def drivers_sentence(columns: list[str], rows: list[list[Any]], resolved: dict[str, Any]) -> str:
    """"Drivers of the Bikes forecast for 2013-12, in units: recent level 593 (up), ..." in the
    tool's order (it lists the largest first)."""
    at = {c: i for i, c in enumerate(columns)}
    month = f" for {resolved['period']}" if resolved.get("period") else ""
    items = [f"{str(r[at['driver']]).replace('_', ' ')} {format_value(r[at['contribution_units']])}"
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
             + f"{r[at['period']]} forecast {format_value(r[at['forecast_p50']])}, actual "
             f"{format_value(r[at['actual']])}" for r in rows]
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
             + f"{format_value(r[at['wape_pct']])}% at {str(r[at['level']]).replace('_', ' ')} level"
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
    points = [_MonthPoint(_series_of_row(at, r), str(r[at["period"]]), r[at["p50"]]) for r in rows]
    series = list(dict.fromkeys(p.series for p in points))
    periods = list(dict.fromkeys(p.period for p in points))
    lead = "Expected units sold"
    middle = "(p50, the middle forecast)"
    if len(series) == 1:
        body = f"{lead} for {series[0]} {middle}: " + _by_month(points)
        if len(points) > 1 and len({p.p50 for p in points}) == 1 and all(is_number(p.p50) for p in points):
            # Bikes in Germany: 256, 256, 256 looked like a fault on the chart (9 Dec 2026).
            body += (". The middle forecast is flat: the model found no trend or season it "
                     "could rely on, so it carries one level forward; the range shows the spread")
    elif len(periods) == 1:
        body = (f"{lead} in {periods[0]} {middle}: "
                + join_with_and([f"{p.series} {p.value}" for p in points]))
    else:
        body = f"{lead} {middle}: " + "; ".join(
            f"{name}: " + _by_month([p for p in points if p.series == name]) for name in series)
    return body + ". The table shows the low-to-high range (p10 to p90)."


@dataclass(frozen=True)
class _MonthPoint:
    """One row of a forecast: whose it is, its month and its middle value."""
    series: str
    period: str
    p50: Any

    @property
    def value(self) -> str:
        """The middle value as written in the sentence."""
        return format_value(self.p50) if is_number(self.p50) else "no forecast"


def _by_month(points: list[_MonthPoint]) -> str:
    """"570 in 2013-12, 540 in 2014-01 and 590 in 2014-02"."""
    return join_with_and([f"{p.value} in {p.period}" for p in points])


def _series_of_row(at: dict[str, int], row: list[Any]) -> str:
    """Whose forecast a row is, in words: "Bikes in Germany", or "all products"."""
    category = row[at["category"]] if "category" in at else None
    territory = row[at["territory"]] if "territory" in at else None
    return f"{category or 'all products'}{f' in {territory}' if territory else ''}"
