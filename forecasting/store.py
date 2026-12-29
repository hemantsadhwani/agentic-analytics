"""The forecast store: one read-only SQLite file per pipeline run.

The pipeline writes it once (``write_store``); the MCP server and the tests only read it
(``open_ro``). Plain ``sqlite3`` and lists of dicts: no pandas here, so the server that serves
forecasts needs no machine-learning library.

Tables (``SCHEMA`` below is the truth):

* ``runs``              one row: which run, model, data and code produced this file
* ``series``            every series at every level, with its history length and status
* ``actuals``           monthly units per series (all three levels)
* ``forecasts``         p10 / p50 / p90 per series and future month (whole units)
* ``forecast_history``  what the champion forecast for past months in the rolling-origin
                        backtest, beside what happened (later: real past forecasts)
* ``backtest_metrics``  one row per model and level: error, bias, coverage, skill
* ``explanations``      named drivers per forecast; a forecast's contributions add up to its p50
* ``drift``             monitoring checks (empty until the moving data clock exists)

A new store is written to a temporary file and moved into place, so a reader never sees a
half-written file.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from agentic_reporting.data.query import connect_ro
from agentic_reporting.data.warehouse import schema_of
from forecasting.warehouse_store import StoreReader

DEFAULT_STORE = "forecasting/out/forecast_store.sqlite"

SCHEMA: dict[str, str] = {
    "runs": """CREATE TABLE runs (
        run_id TEXT PRIMARY KEY, generated_at TEXT NOT NULL, as_of TEXT NOT NULL,
        trained_through TEXT NOT NULL, data_hash TEXT NOT NULL, git_commit TEXT NOT NULL,
        model_name TEXT NOT NULL, model_version TEXT NOT NULL, horizon INTEGER NOT NULL,
        config_json TEXT NOT NULL)""",
    "series": """CREATE TABLE series (
        series_id TEXT PRIMARY KEY, level TEXT NOT NULL, category TEXT, territory TEXT,
        history_months INTEGER NOT NULL, first_month TEXT NOT NULL, last_month TEXT NOT NULL,
        status TEXT NOT NULL, model_name TEXT NOT NULL)""",
    "actuals": """CREATE TABLE actuals (
        series_id TEXT NOT NULL, period TEXT NOT NULL, units REAL NOT NULL,
        PRIMARY KEY (series_id, period))""",
    "forecasts": """CREATE TABLE forecasts (
        series_id TEXT NOT NULL, period TEXT NOT NULL, step INTEGER NOT NULL,
        p10 REAL NOT NULL, p50 REAL NOT NULL, p90 REAL NOT NULL, model_name TEXT NOT NULL,
        PRIMARY KEY (series_id, period))""",
    "forecast_history": """CREATE TABLE forecast_history (
        series_id TEXT NOT NULL, period TEXT NOT NULL, step INTEGER NOT NULL,
        cutoff TEXT NOT NULL, p10 REAL NOT NULL, p50 REAL NOT NULL, p90 REAL NOT NULL,
        actual REAL NOT NULL, PRIMARY KEY (series_id, period, step))""",
    # wape, bias, coverage_80 and skill_vs_baseline are FRACTIONS (0.256 = 25.6%), not percentages.
    "backtest_metrics": """CREATE TABLE backtest_metrics (
        model_name TEXT NOT NULL, level TEXT NOT NULL, series INTEGER NOT NULL,
        origins INTEGER NOT NULL, wape REAL, mase REAL, bias REAL, coverage_80 REAL,
        pinball REAL, skill_vs_baseline REAL, is_champion INTEGER NOT NULL,
        PRIMARY KEY (model_name, level))""",
    "explanations": """CREATE TABLE explanations (
        series_id TEXT NOT NULL, period TEXT NOT NULL, driver TEXT NOT NULL,
        contribution_units REAL NOT NULL, direction TEXT NOT NULL,
        PRIMARY KEY (series_id, period, driver))""",
    "drift": """CREATE TABLE drift (
        check_name TEXT PRIMARY KEY, value REAL, threshold REAL, status TEXT NOT NULL)""",
}
TABLES: tuple[str, ...] = tuple(SCHEMA)


def _insert(conn: sqlite3.Connection, table: str, rows: Iterable[Mapping[str, Any]]) -> int:
    rows = list(rows)
    if not rows:
        return 0
    cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
    extra = set(rows[0]) - set(cols)
    if extra:
        raise ValueError(f"{table}: unknown column(s) {sorted(extra)}")
    marks = ", ".join("?" for _ in cols)
    conn.executemany(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({marks})",
                     [[r.get(c) for c in cols] for r in rows])
    return len(rows)


def write_store(path: str | Path, *, run: Mapping[str, Any],
                **tables: Iterable[Mapping[str, Any]]) -> Path:
    """Write a complete store. ``run`` is the one ``runs`` row; every other keyword is a
    table name from ``SCHEMA`` with its rows as dicts (missing tables are created empty)."""
    unknown = set(tables) - set(TABLES)
    if unknown:
        raise ValueError(f"unknown table(s) {sorted(unknown)}")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.unlink(missing_ok=True)
    conn = sqlite3.connect(tmp)
    try:
        for ddl in SCHEMA.values():
            conn.execute(ddl)
        _insert(conn, "runs", [run])
        for name, rows in tables.items():
            _insert(conn, name, rows)
        conn.commit()
    finally:
        conn.close()
    os.replace(tmp, path)
    return path


def open_ro(path: str | Path | None = None) -> sqlite3.Connection | StoreReader:
    """Open the store read-only (the product's own lock: ``mode=ro`` and ``query_only``). A marker file
    opens the run it names in the warehouse (``warehouse_store.py``); both answer the same calls."""
    conn = connect_ro(path or os.environ.get("FORECAST_STORE") or DEFAULT_STORE)
    schema = schema_of(conn)
    return StoreReader(conn, schema) if schema else conn


def fetch(conn: sqlite3.Connection, sql: str,
          params: Iterable[Any] = ()) -> tuple[list[str], list[list[Any]]]:
    cur = conn.execute(sql, tuple(params))
    return [d[0] for d in cur.description], [list(r) for r in cur.fetchall()]


def run_meta(conn: sqlite3.Connection) -> dict[str, Any]:
    """The store's one ``runs`` row as a dict (raises if the store is empty)."""
    cols, rows = fetch(conn, "SELECT * FROM runs")
    if len(rows) != 1:
        raise ValueError(f"a forecast store holds exactly one run, found {len(rows)}")
    return dict(zip(cols, rows[0], strict=True))
