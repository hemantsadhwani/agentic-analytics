"""The names file: every table's columns and all the names, but no sales row and no customer (ADR-0050).

The app opens it where it opened the full database before. It reads the products, stores and places
from it, checks each query against it, and finds in it which warehouse schema holds the numbers.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from agentic_reporting.data.warehouse import PUBLISHED
from sales_pipeline.contract import Contract
from sales_pipeline.storage import Store
from sales_pipeline.today_db import build_today_db

NOT_IN_NAMES = ("FactInternetSales", "FactResellerSales", "FactInternetSalesReason", "DimCustomer")


def build_names_file(store: Store, contract: Contract, version: str, schema: str, path: Path) -> Path:
    """Write the names file of ``version``, whose numbers are in the warehouse schema ``schema``."""
    build_today_db(store, contract, version, path, without_rows=NOT_IN_NAMES)
    con = sqlite3.connect(path)
    try:
        con.execute(f"CREATE TABLE {PUBLISHED} (version TEXT NOT NULL, schema TEXT NOT NULL)")
        con.execute(f"INSERT INTO {PUBLISHED} VALUES (?, ?)", (version, schema))
        con.commit()
    finally:
        con.close()
    return path
