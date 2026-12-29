"""``monthly_sales``: month totals, with the governed formulas of ``specs/metrics.yaml`` run as written.

The formulas are SQL over the sales view of today's database (``FactSales``, ``SalesAmount`` ...).
So the gold rows are put in a small in-memory table with those names, and each formula runs there.
Money goes in as whole ten-thousandths of a dollar: sums are exact, no floating-point number adds up.
"""

from __future__ import annotations

import sqlite3
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from agentic_reporting.data.schema_graph import Metric, load_metrics
from sales_pipeline.clean import Row
from sales_pipeline.contract import FACT, Column, Contract
from samples.load_adventureworks import SALES_VIEW

UNITS_PER_DOLLAR = 10_000           # money has four decimals, so this makes it a whole number


def _as_stored(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value * UNITS_PER_DOLLAR)
    return value.isoformat() if hasattr(value, "isoformat") else value


def _add_sales_view(con: sqlite3.Connection, names: dict[str, str], rows: list[Row],
                    subcategories: dict[Any, Any]) -> None:
    """The gold sales rows as ``FactSales``, plus the two grouping columns it does not have."""
    columns = ", ".join(f'"{name}"' for name in [*names.values(), "month", "subcategory_key"])
    con.execute(f'CREATE TABLE "{SALES_VIEW}" ({columns})')
    marks = ", ".join("?" * (len(names) + 2))
    con.executemany(f'INSERT INTO "{SALES_VIEW}" VALUES ({marks})', (
        [*(_as_stored(row[name]) for name in names), row["order_date"].isoformat()[:7],
         subcategories.get(row["product_key"])] for row in rows))


def _governed(columns: list[Column]) -> list[tuple[Column, Metric]]:
    metrics = {m.name: m for m in load_metrics()}
    return [(c, metrics[c.metric]) for c in columns if c.metric]


def _result(value: Any, column: Column, metric: Metric) -> Any:
    """A formula's result in the column's type; money back from ten-thousandths to dollars."""
    if value is None or column.type == "bigint":
        return value
    exact = Decimal(repr(value))
    if metric.unit == "usd":
        exact /= UNITS_PER_DOLLAR
    decimals = int(column.type.rstrip(")").split(",")[1])
    return exact.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)


def monthly_sales(contract: Contract, sales: list[Row], products: list[Row]) -> list[Row]:
    """One row for each month, channel, territory and product subcategory."""
    fact = next(t for t in contract.tables if t.silver == FACT)
    names = {c.name: c.source or c.name.capitalize() for c in fact.columns}
    keys = contract.monthly_sales.key
    key_sql = ", ".join(f'"{names.get(key, key)}"' for key in keys)
    formulas = _governed(contract.monthly_sales.columns)
    formula_sql = ", ".join(metric.expression for _, metric in formulas)
    con = sqlite3.connect(":memory:")
    try:
        _add_sales_view(con, names, sales, {p["product_key"]: p["subcategory_key"] for p in products})
        found = con.execute(f'SELECT {key_sql}, {formula_sql} FROM "{SALES_VIEW}" '
                            f'GROUP BY {key_sql} ORDER BY {key_sql}').fetchall()
    finally:
        con.close()
    out = []
    for values in found:
        row = dict(zip(keys, values, strict=False))
        for value, (column, metric) in zip(values[len(keys):], formulas, strict=True):
            row[column.name] = _result(value, column, metric)
        out.append(row)
    return out
