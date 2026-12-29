"""Load a published version into the warehouse, then switch the app to it (ADR-0050).

    load_live(store, contract, Warehouse(url, readers, names_in))
    let_readers_in(warehouse)           # a deploy added a reader: no table and no version is touched

Each version gets its own schema, ``sales_<version>``: the gold tables, and on top of them views with
the names the app has always used (``FactSales``, ``DimProduct``). Nobody reads a schema before it is
complete, because the app learns its name only from the names file, and that is written last.

A load that died halfway left no mark, so the next run starts that schema again.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from agentic_reporting.data.warehouse import connect
from agentic_reporting.data.warehouse_write import (
    Readers,
    copy_rows,
    drop_old,
    let_read,
    let_sign_in,
    table_exists,
)
from sales_pipeline.contract import Column, Contract, Table
from sales_pipeline.names_file import build_names_file
from sales_pipeline.parquet import read_rows, table_key
from sales_pipeline.publish import read_pointer
from sales_pipeline.storage import Store
from samples.load_adventureworks import SALES_VIEW, SALES_VIEW_COLUMNS, SCHEMA

NAMES_KEY = "data/sales_names.sqlite"       # the one file the app opens
KEEP_VERSIONS = 3                           # an app that started earlier still reads the version it opened
DONE = "load_done"                          # a schema without this table is not complete
# As the app reads them. A date is text, as in SQLite: turning 121,253 dates into text for each question took
# most of its time.
_TYPES = {"string": "text", "date": "text", "bigint": "integer"}
# The database stores rows in the order of the key. Sales lie in date order, so one month is found at once.
_FIRST_IN_KEY = {"fact_sales": "order_date"}


class LoadMismatch(RuntimeError):
    """The warehouse does not hold what gold holds. The app stays on the version before."""


@dataclass(frozen=True)
class Warehouse:
    """``url`` signs in as the owner. ``names_in`` is where the app looks for the names file: the
    product's artifacts bucket on AWS, the pipeline's own store when it is None."""
    url: str
    readers: Readers = Readers()
    names_in: Store | None = None


def load_live(store: Store, contract: Contract, warehouse: Warehouse) -> str:
    """Bring the warehouse and the names file to the live version. Returns its schema, "" when none."""
    live = read_pointer(store).live
    if live is None:
        return ""
    schema = f"sales_{live.version}"
    owner = connect(warehouse.url, read_only=False)
    try:
        if not table_exists(owner, schema, DONE):
            _fill(owner, store, contract, live.version, warehouse.url)
        let_read(owner, schema, warehouse.readers)
        _switch_the_app(store, contract, live.version, warehouse.names_in or store)
        drop_old(owner, "sales_v", schema, KEEP_VERSIONS)
    finally:
        owner.close()
    return schema


def let_readers_in(warehouse: Warehouse) -> None:
    """Every AWS role in ``warehouse.readers`` may sign in as the reader from now on."""
    owner = connect(warehouse.url, read_only=False)
    try:
        let_sign_in(owner, warehouse.readers)
    finally:
        owner.close()


def _switch_the_app(store: Store, contract: Contract, version: str, names_in: Store) -> None:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "names.sqlite"
        names = build_names_file(store, contract, version, f"sales_{version}", path).read_bytes()
    if names_in.get(NAMES_KEY) != names:
        names_in.put(NAMES_KEY, names, "application/octet-stream")


# ------------------------------------------------------------------ one schema
def _fill(owner: Any, store: Store, contract: Contract, version: str, url: str) -> None:
    """Tables, rows, views, the check, and last the mark that says complete."""
    schema = f"sales_{version}"
    owner.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    owner.execute(f"CREATE SCHEMA {schema}")
    for table in contract.tables:
        rows = read_rows(store, table_key("gold", version, table.gold), [c.name for c in table.columns])
        owner.execute(_create_table(schema, table))
        names = [c.name for c in table.columns]
        copy_rows(url, f"{schema}.{table.gold}", names, [[row[name] for name in names] for row in rows])
        _check(owner, f"{schema}.{table.gold}", table.columns, rows)
    for name, select in views(contract).items():
        owner.execute(f"CREATE VIEW {schema}.{name.lower()} AS {select.format(schema=schema)}")
    owner.execute(f"CREATE TABLE {schema}.{DONE} (loaded boolean)")


def _create_table(schema: str, table: Table) -> str:
    first = _FIRST_IN_KEY.get(table.gold)
    key = [first, *table.key] if first else table.key
    columns = [f"{c.name} {_TYPES.get(c.type, c.type)}{' NOT NULL' if c.name in key else ''}"
               for c in table.columns]
    return f"CREATE TABLE {schema}.{table.gold} ({', '.join(columns)}, PRIMARY KEY ({', '.join(key)}))"


def _check(owner: Any, table: str, columns: list[Column], rows: list[dict[str, Any]]) -> None:
    """The same number of rows, and every money column adds up to the last digit."""
    money = [c.name for c in columns if c.type.startswith("decimal")]
    sums = "".join(f", COALESCE(SUM({name}), 0)" for name in money)
    found = owner.execute(f"SELECT COUNT(*){sums} FROM {table}").fetchone()
    expected = (len(rows), *(sum((r[name] or Decimal(0) for r in rows), Decimal(0)) for name in money))
    if tuple(found) != expected:
        raise LoadMismatch(f"{table}: loaded {tuple(map(str, found))}, gold has {tuple(map(str, expected))}")


# ------------------------------------------------------------------ the names the app uses
def views(contract: Contract) -> dict[str, str]:
    """One view for each table of today's database: the same names, and money as a plain number.
    ``{schema}`` stands for the schema."""
    out = {}
    for source_table, spec in SCHEMA.items():
        table = contract.table_of_file(source_table)
        if table is None:
            raise ValueError(f"the contract has no table for {source_table}")
        constants = table.files[source_table].set
        only = " AND ".join(f"{column} = '{value}'" for column, value in constants.items())
        out[source_table] = _view(table, [name for name, _ in spec["cols"]], only)
    sales = contract.table_of_file("FactInternetSales")
    out[SALES_VIEW] = _view(sales, SALES_VIEW_COLUMNS, "", first="channel AS Channel, ")
    return out


def _view(table: Table, wanted: list[str], only: str, first: str = "") -> str:
    by_source = {c.source: c for c in table.columns if c.source}
    columns = ", ".join(f"{_as_the_app_reads_it(by_source[name])} AS {name}" for name in wanted)
    return f"SELECT {first}{columns} FROM {{schema}}.{table.gold}" + (f" WHERE {only}" if only else "")


def _as_the_app_reads_it(column: Column) -> str:
    if column.type.startswith("decimal"):
        return f"CAST({column.name} AS double precision)"
    return column.name

