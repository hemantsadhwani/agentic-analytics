"""From a gold number back to the raw file and row.

    rows_behind(store, contract, version, {"month": "2013-11", "channel": "Internet", "territory_key": 7})

A month total leads to its sales rows; each sales row carries ``raw_file`` and ``raw_row``; those two
lead to the exact line that arrived. The line is read from raw, so what is shown is the source itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sales_pipeline.clean import raw_lines
from sales_pipeline.contract import FACT, Contract
from sales_pipeline.parquet import read_rows, table_key
from sales_pipeline.raw import RawFile, raw_files
from sales_pipeline.storage import Store


@dataclass(frozen=True)
class Origin:
    """One gold sales row and the raw line it came from."""
    row: dict[str, Any]
    raw_file: RawFile
    raw_row: int
    raw_line: str


def rows_behind(store: Store, contract: Contract, version: str, wanted: dict[str, Any],
                limit: int = 20) -> list[Origin]:
    """The sales rows with these values, each with its raw line. ``month`` and ``subcategory_key`` work."""
    sales = read_rows(store, table_key("gold", version, "fact_sales"))
    products = read_rows(store, table_key("gold", version, "dim_product"), ["product_key", "subcategory_key"])
    subcategories = {p["product_key"]: p["subcategory_key"] for p in products}
    for row in sales:
        row["month"] = row["order_date"].isoformat()[:7]
        row["subcategory_key"] = subcategories[row["product_key"]]
    found = [r for r in sales if all(r[name] == value for name, value in wanted.items())][:limit]
    return _with_raw_lines(store, contract, found)


def _with_raw_lines(store: Store, contract: Contract, rows: list[dict[str, Any]]) -> list[Origin]:
    fact = next(t for t in contract.tables if t.silver == FACT)
    files = {f.sha256: f for f in raw_files(store) if f.source_table in fact.files}
    lines: dict[str, dict[int, str]] = {}
    for sha in {r["raw_file"] for r in rows}:
        numbers = {r["raw_row"] for r in rows if r["raw_file"] == sha}
        data = store.get(files[sha].raw_key) or b""
        wanted = (line for line in raw_lines(data) if line.number in numbers)
        lines[sha] = {line.number: "|".join(line.fields) for line in wanted}
    return [Origin(r, files[r["raw_file"]], r["raw_row"], lines[r["raw_file"]][r["raw_row"]]) for r in rows]
