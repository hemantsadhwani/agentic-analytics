"""The forecast store in the warehouse (ADR-0050): one schema for each run, and a marker file.

The pipeline writes its store as a file, as before. ``publish`` copies the rows to the warehouse and
empties the file, which then says only which schema holds the run. The file goes to the same place
in S3, so every reader finds it as before; ``open_marked`` gives a reader that asks the warehouse.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from agentic_reporting.data import warehouse
from agentic_reporting.data.warehouse_write import Readers, copy_rows, drop_old, let_read

PREFIX = "forecast_"
KEEP_RUNS = 3
ALL_ROWS = 1_000_000                    # the tools cap their own answers; the store never does
_TYPES = {"TEXT": "text", "INTEGER": "integer", "REAL": "double precision"}


class LoadMismatch(RuntimeError):
    """The warehouse does not hold every row of the store. The run before stays live."""


class StoreReader:
    """Reads a run's tables with the store's own SQL. It has the calls the tools and the demand agent use."""

    def __init__(self, marker: sqlite3.Connection, schema: str) -> None:
        self._marker = marker
        self._target = warehouse.Target(schema, warehouse.column_kinds(marker), ALL_ROWS)
        self.description: Any = None
        self._rows: Iterator[tuple[Any, ...]] = iter(())

    def execute(self, sql: str, params: Iterable[Any] = ()) -> StoreReader:
        """SQLite checks the query on the empty tables and names its columns; the rows are the warehouse's."""
        values = tuple(params)
        self.description = self._marker.execute(sql, values).description
        self._rows = iter(warehouse.read_rows(sql, self._target, values))
        return self

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)

    def fetchone(self) -> tuple[Any, ...] | None:
        return next(self._rows, None)

    def close(self) -> None:
        self._marker.close()


def publish(store_file: Path, run_id: str, url: str, readers: Readers) -> str:
    """Copy the run to the warehouse and leave the marker in ``store_file``. Returns the schema."""
    schema = PREFIX + re.sub(r"[^a-z0-9]", "_", run_id.lower())
    con = sqlite3.connect(store_file)
    owner = warehouse.connect(url, read_only=False)
    try:
        owner.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        owner.execute(f"CREATE SCHEMA {schema}")
        tables = [name for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        for table in tables:
            _copy_table(con, owner, f"{schema}.{table}", url)
        let_read(owner, schema, readers)
        _leave_the_marker(con, tables, run_id, schema)
        drop_old(owner, PREFIX, schema, KEEP_RUNS)
    finally:
        owner.close()
        con.close()
    return schema


def _copy_table(con: sqlite3.Connection, owner: Any, table: str, url: str) -> None:
    """The columns and the primary key of the file's table, then its rows, counted."""
    name = table.split(".", 1)[1]
    info = con.execute(f"PRAGMA table_info({name})").fetchall()
    columns = [f"{column[1]} {_TYPES[column[2]]}" for column in info]
    key = [column[1] for column in sorted(info, key=lambda c: c[5]) if column[5]]
    primary_key = ", ".join(key)
    owner.execute(f"CREATE TABLE {table} ({', '.join(columns)}, PRIMARY KEY ({primary_key}))")
    rows = con.execute(f"SELECT * FROM {name}").fetchall()
    copy_rows(url, table, [column[1] for column in info], rows)
    loaded = owner.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    if loaded != len(rows):
        raise LoadMismatch(f"{table}: {loaded} rows loaded, the store has {len(rows)}")


def _leave_the_marker(con: sqlite3.Connection, tables: list[str], run_id: str, schema: str) -> None:
    for table in tables:
        con.execute(f"DELETE FROM {table}")
    con.execute(f"CREATE TABLE {warehouse.PUBLISHED} (version TEXT NOT NULL, schema TEXT NOT NULL)")
    con.execute(f"INSERT INTO {warehouse.PUBLISHED} VALUES (?, ?)", (run_id, schema))
    con.commit()
    con.execute("VACUUM")
