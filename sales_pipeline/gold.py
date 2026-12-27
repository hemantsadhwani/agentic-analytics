"""Gold: the agreed tables of one version, made only from that version's silver files."""

from __future__ import annotations

from sales_pipeline.contract import Contract
from sales_pipeline.monthly import monthly_sales
from sales_pipeline.parquet import read_rows, table_key, write_rows
from sales_pipeline.storage import Store


def write_gold(store: Store, contract: Contract, version: str) -> None:
    """Write every gold table. Sales are sorted by date, so a query on one month reads few blocks."""
    columns = contract.gold_columns()
    rows = {t.gold: read_rows(store, table_key("silver", version, t.silver)) for t in contract.tables}
    rows["fact_sales"].sort(key=lambda r: (r["order_date"], r["channel"], r["order_number"], r["order_line"]))
    rows[contract.monthly_sales.gold] = monthly_sales(contract, rows["fact_sales"], rows["dim_product"])
    for name, table_rows in rows.items():
        write_rows(store, table_key("gold", version, name), columns[name], table_rows)
