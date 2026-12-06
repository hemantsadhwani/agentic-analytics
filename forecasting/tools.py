"""The five forecast tools as plain functions: an open store in, a ``ToolResult`` out.

The MCP server (``mcp_server.py``) is only a wrapper around these functions, so they can be
tested without any protocol. Each function:

* reads the store with SQL (the connection is already read-only, see ``store.open_ro``);
* returns a table whose columns are exactly ``contracts.COLUMNS[<tool>]``;
* copies ``meta`` from the store's one ``runs`` row, so every table says where it came from;
* never raises for a bad business request. An unknown series, a horizon that is too long or
  an empty date range is a *status* with no rows. The server refuses; it never guesses.

Rounding is done here, once: units as stored (whole numbers come back as ``int``),
percentages to 1 decimal (12.5 means 12.5%), MASE to 2 decimals. The tools also do the
arithmetic a report needs (change against last year, forecast error), so the model never has to.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from forecasting import contracts
from forecasting.contracts import (
    BacktestReportIn,
    ExplainForecastIn,
    ForecastVsActualIn,
    GetForecastIn,
    ListSeriesIn,
    Meta,
    ToolResult,
)
from forecasting.store import fetch, run_meta

LEVEL_ORDER = "CASE level WHEN 'total' THEN 0 WHEN 'category' THEN 1 ELSE 2 END"


# ------------------------------------------------------------------ small helpers
def units(value: float | None) -> int | float | None:
    """A unit count as stored; ``900.0`` comes back as ``900``."""
    if value is None:
        return None
    return int(value) if float(value).is_integer() else value


def pct(value: float | None) -> float | None:
    """A percentage rounded to 1 decimal; ``None`` stays ``None``."""
    return None if value is None else round(value, 1)


def last_year(period: str) -> str:
    """The same month one year earlier: ``2014-01`` → ``2013-01``."""
    return f"{int(period[:4]) - 1:04d}{period[4:]}"


def change_pct(now: float, before: float | None) -> float | None:
    """100·(now − before)/before, or ``None`` when ``before`` is missing or 0."""
    if before is None or before == 0:
        return None
    return pct(100 * (now - before) / before)


def make_meta(conn: sqlite3.Connection, source: str = "forecast_store") -> Meta:
    """``meta`` for a table: the store's one ``runs`` row plus where the rows come from.

    A tool may set ``meta.note`` afterwards (for example, which series it left out).
    """
    run = run_meta(conn)
    return Meta(run_id=run["run_id"], model_name=run["model_name"], model_version=run["model_version"],
                trained_through=run["trained_through"], as_of=run["as_of"], data_hash=run["data_hash"],
                generated_at=run["generated_at"], source=source)


def result(tool: str, status: str, meta: Meta, rows: list[list[Any]] | None = None) -> ToolResult:
    """A ``ToolResult`` with the tool's columns. A status other than ``ok`` carries no rows."""
    rows = rows or []
    if status == "ok" and not rows:
        status = "no_data"
    return ToolResult(status=status, columns=contracts.COLUMNS[tool], rows=rows if status == "ok" else [],
                      meta=meta)


def placeholders(values: list[Any]) -> str:
    return ", ".join("?" for _ in values)


# ------------------------------------------------------------------ which series a request means
def pick_series(conn: sqlite3.Connection, level: str, category: str | None,
                territory: str | None) -> list[dict[str, Any]]:
    """The ``series`` rows a request names, ordered by series id. Empty means ``unknown_series``.

    ``total`` takes no category or territory; ``category`` takes no territory. Anything the
    store does not hold (a misspelt category, a territory that does not exist) matches nothing.
    """
    if level == "total" and (category or territory):
        return []
    if level == "category" and territory:
        return []
    sql = "SELECT series_id, status FROM series WHERE level = ?"
    params: list[Any] = [level]
    if category:
        sql, params = sql + " AND category = ?", params + [category]
    if territory:
        sql, params = sql + " AND territory = ?", params + [territory]
    cols, rows = fetch(conn, sql + " ORDER BY series_id", params)
    return [dict(zip(cols, r, strict=True)) for r in rows]


def usable_series(series: list[dict[str, Any]]) -> tuple[list[str], str | None]:
    """Split picked series into the ids to answer for and a note naming those left out.

    A ``too_short`` series is never forecast in a table: it has under ``MIN_HISTORY`` months.
    """
    keep = [s["series_id"] for s in series if s["status"] == "ok"]
    left_out = [s["series_id"] for s in series if s["status"] != "ok"]
    if not left_out:
        return keep, None
    note = (f"Left out (too_short: under {contracts.MIN_HISTORY} months of history): "
            f"{', '.join(left_out)}.")
    return keep, note


def series_refusal(series: list[dict[str, Any]]) -> tuple[str | None, list[str], str | None]:
    """Apply the series rules shared by ``get_forecast`` and ``forecast_vs_actual``.

    Returns ``(status, series_ids, note)``. ``status`` is ``None`` when the request may go on.
    """
    if not series:
        return "unknown_series", [], None
    keep, note = usable_series(series)
    if not keep:
        return "too_short", [], note
    return None, keep, note


# ------------------------------------------------------------------ the five tools
def list_series(conn: sqlite3.Connection, args: ListSeriesIn) -> ToolResult:
    """Every series in the store, or every series of one level."""
    sql = "SELECT series_id, level, category, territory, history_months, status FROM series"
    params: list[Any] = []
    if args.level:
        sql, params = sql + " WHERE level = ?", [args.level]
    _, rows = fetch(conn, f"{sql} ORDER BY {LEVEL_ORDER}, series_id", params)
    return result("list_series", "ok", make_meta(conn), rows)


def forecast_rows(conn: sqlite3.Connection, ids: list[str], horizon: int) -> list[list[Any]]:
    """The first ``horizon`` forecast months of each series, with last year's actual beside them."""
    sql = (f"SELECT f.series_id, s.category, s.territory, f.period, f.p10, f.p50, f.p90 "
           f"FROM forecasts f JOIN series s ON s.series_id = f.series_id "
           f"WHERE f.series_id IN ({placeholders(ids)}) AND f.step <= ? ORDER BY f.series_id, f.period")
    _, found = fetch(conn, sql, [*ids, horizon])
    rows = []
    for sid, category, territory, period, p10, p50, p90 in found:
        _, before = fetch(conn, "SELECT units FROM actuals WHERE series_id = ? AND period = ?",
                          [sid, last_year(period)])
        last = before[0][0] if before else None
        rows.append([sid, category, territory, period, units(p10), units(p50), units(p90),
                     units(last), change_pct(p50, last)])
    return rows


def get_forecast(conn: sqlite3.Connection, args: GetForecastIn) -> ToolResult:
    """p10 / p50 / p90 for the next months, with the same month last year and the change."""
    meta = make_meta(conn)
    if args.horizon_months > contracts.HORIZON:
        return result("get_forecast", "out_of_horizon", meta)
    if args.as_of and args.as_of > meta.as_of:
        return result("get_forecast", "stale", meta)
    status, ids, note = series_refusal(pick_series(conn, args.level, args.category, args.territory))
    meta.note = note
    if status:
        return result("get_forecast", status, meta)
    return result("get_forecast", "ok", meta, forecast_rows(conn, ids, args.horizon_months))


def forecast_vs_actual(conn: sqlite3.Connection, args: ForecastVsActualIn) -> ToolResult:
    """One-month-ahead backtest forecasts beside what happened, for past months."""
    meta = make_meta(conn, source="backtest")
    status, ids, note = series_refusal(pick_series(conn, args.level, args.category, args.territory))
    meta.note = note
    if status:
        return result("forecast_vs_actual", status, meta)
    if args.from_period and args.to_period and args.from_period > args.to_period:
        return result("forecast_vs_actual", "no_data", meta)
    sql = (f"SELECT series_id, period, p10, p50, p90, actual FROM forecast_history "
           f"WHERE step = 1 AND series_id IN ({placeholders(ids)})")
    params: list[Any] = list(ids)
    if args.from_period:
        sql, params = sql + " AND period >= ?", params + [args.from_period]
    if args.to_period:
        sql, params = sql + " AND period <= ?", params + [args.to_period]
    _, found = fetch(conn, sql + " ORDER BY series_id, period", params)
    rows = []
    for sid, period, p10, p50, p90, actual in found:
        error = p50 - actual
        abs_pct = None if actual == 0 else pct(100 * abs(error) / actual)
        inside = "yes" if p10 <= actual <= p90 else "no"
        rows.append([sid, period, units(p50), units(actual), units(error), abs_pct, inside])
    return result("forecast_vs_actual", "ok", meta, rows)


def explain_forecast(conn: sqlite3.Connection, args: ExplainForecastIn) -> ToolResult:
    """The named drivers of one forecast, largest first. They add up to its p50."""
    meta = make_meta(conn)
    _, found = fetch(conn, "SELECT status FROM series WHERE series_id = ?", [args.series_id])
    if not found:
        return result("explain_forecast", "unknown_series", meta)
    if found[0][0] != "ok":
        return result("explain_forecast", "too_short", meta)
    _, forecast = fetch(conn, "SELECT p50 FROM forecasts WHERE series_id = ? AND period = ?",
                        [args.series_id, args.period])
    if not forecast:
        return result("explain_forecast", "out_of_horizon", meta)
    _, rows = fetch(conn, "SELECT driver, contribution_units, direction FROM explanations "
                          "WHERE series_id = ? AND period = ? "
                          "ORDER BY abs(contribution_units) DESC, driver",
                    [args.series_id, args.period])
    meta.note = (f"The contributions add up to the forecast p50 of {units(forecast[0][0])} units "
                 f"for {args.series_id} in {args.period}.")
    return result("explain_forecast", "ok", meta, [[d, units(c), direction] for d, c, direction in rows])


def backtest_report(conn: sqlite3.Connection, args: BacktestReportIn) -> ToolResult:
    """Backtest scores per model and level, champion rows first. Fractions become percentages."""
    sql = ("SELECT model_name, level, series, origins, wape, mase, bias, coverage_80, "
           "skill_vs_baseline, is_champion FROM backtest_metrics WHERE 1 = 1")
    params: list[Any] = []
    if args.model_name:
        sql, params = sql + " AND model_name = ?", params + [args.model_name]
    if args.level:
        sql, params = sql + " AND level = ?", params + [args.level]
    _, found = fetch(conn, f"{sql} ORDER BY is_champion DESC, model_name, {LEVEL_ORDER}", params)
    rows = []
    for name, level, series, origins, wape, mase, bias, coverage, skill, champion in found:
        rows.append([name, level, series, origins, percent_of(wape),
                     None if mase is None else round(mase, 2), percent_of(bias),
                     percent_of(coverage), percent_of(skill), "yes" if champion else "no"])
    return result("backtest_report", "ok", make_meta(conn), rows)


def percent_of(fraction: float | None) -> float | None:
    """A stored fraction (0.123) as a percentage (12.3)."""
    return None if fraction is None else pct(100 * fraction)


# The one table the server, the client and the tests share: tool name → (input model, function).
TOOL_FUNCTIONS = {
    "list_series": (ListSeriesIn, list_series),
    "get_forecast": (GetForecastIn, get_forecast),
    "forecast_vs_actual": (ForecastVsActualIn, forecast_vs_actual),
    "explain_forecast": (ExplainForecastIn, explain_forecast),
    "backtest_report": (BacktestReportIn, backtest_report),
}
