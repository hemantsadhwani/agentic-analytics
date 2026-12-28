"""Today's database, built from gold: same tables, same column names, same rows.

It is the proof that gold can replace the file the live site reads: the product's own SQL runs on
both and the answers are compared (``eval/sales_gold_eval.py``). The site itself is not changed.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path
from typing import Any

from sales_pipeline.clean import Row
from sales_pipeline.contract import Contract, Table
from sales_pipeline.parquet import read_rows, table_key
from sales_pipeline.storage import Store
from samples.load_adventureworks import SCHEMA, create_table, finish


def _as_today(value: Any) -> Any:
    """Today's file keeps money as floating-point numbers and dates as text."""
    if isinstance(value, Decimal):
        return float(value)
    return value.isoformat() if hasattr(value, "isoformat") else value


def _rows_of_file(table: Table, source_table: str, rows: list[Row]) -> list[Row]:
    """The gold rows that came from one source table, in the order of the source."""
    constants = table.files[source_table].set
    mine = [r for r in rows if all(r[name] == value for name, value in constants.items())]
    return sorted(mine, key=lambda r: r["raw_row"])


def build_today_db(store: Store, contract: Contract, version: str, path: Path,
                   without_rows: tuple[str, ...] = ()) -> Path:
    """Write the SQLite file. Foreign keys are checked, as in the original loader.

    The tables in ``without_rows`` are made with their columns only (``names_file.py``)."""
    path.unlink(missing_ok=True)
    con = sqlite3.connect(path)
    try:
        for source_table, spec in SCHEMA.items():
            if source_table in without_rows:
                create_table(con, source_table)
                continue
            table = contract.table_of_file(source_table)
            if table is None:
                raise ValueError(f"the contract has no table for {source_table}")
            names = {c.source: c.name for c in table.columns if c.source}
            wanted = [names[column] for column, _ in spec["cols"]]
            gold = read_rows(store, table_key("gold", version, table.gold))
            rows = _rows_of_file(table, source_table, gold)
            create_table(con, source_table)
            con.executemany(f'INSERT INTO "{source_table}" VALUES ({", ".join("?" * len(wanted))})',
                            ([_as_today(row[name]) for name in wanted] for row in rows))
        finish(con)
    finally:
        con.close()
    return path
