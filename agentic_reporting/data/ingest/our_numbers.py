"""Our own prices and sales, read from the sales data for the clash check (ADR-0048). No model.

    ours = load("samples/adventureworks.sqlite")
    ours.prices["bk-m68b-38"]["list price"]            # {2294.99}
    ours.sales("internet", start, end, country="France")   # dollars, or None when we cannot say

``None`` means "we cannot say", never "zero": a period our data does not cover from its first day to its
last, or one without a single sale.

Everything is asked through ``run_query``: the file may hold only names, with the numbers in the warehouse
(ADR-0050). Read straight from such a file, every sale would be missing and the check would never speak.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

from agentic_reporting.agents.sales_chat.sql_writer import sql_literal
from agentic_reporting.data.query import run_query

PRICE_COLUMNS = {"list price": "ListPrice", "dealer price": "DealerPrice", "standard cost": "StandardCost"}
CHANNEL_TABLES = {"internet": "FactInternetSales", "reseller": "FactResellerSales"}
MOST_ROWS = 50_000            # all products at once: ``run_query`` gives 200 rows unless told otherwise


def plain(text: str) -> str:
    """Lower case, single spaces: how names and labels are compared."""
    return " ".join(text.casefold().split())


@dataclass
class OurNumbers:
    db: Path
    numbers: set[str] = field(default_factory=set)                              # product numbers
    prices: dict[str, dict[str, set[float]]] = field(default_factory=dict)      # number, name or model
    spoken: dict[str, str] = field(default_factory=dict)                        # name without commas -> name
    full_names: dict[str, str] = field(default_factory=dict)                    # name -> as written, no comma
    countries: dict[str, str] = field(default_factory=dict)                     # plain name -> our name
    categories: dict[str, str] = field(default_factory=dict)
    dates: dict[str, tuple[str, str]] = field(default_factory=dict)             # channel -> first, last day

    def add_product(self, row: dict[str, Any]) -> None:
        self.numbers.add(plain(row["ProductAlternateKey"]))
        full = row["EnglishProductName"]
        self.full_names[plain(full)] = " ".join(full.replace(",", "").split())
        for name in (row["ProductAlternateKey"], row["EnglishProductName"], row["ModelName"]):
            if not name:
                continue
            self.spoken[plain(name).replace(",", "")] = plain(name)
            known = self.prices.setdefault(plain(name), {kind: set() for kind in PRICE_COLUMNS})
            for kind, column in PRICE_COLUMNS.items():
                if row[column]:
                    known[kind].add(round(float(row[column]), 2))

    def covers(self, channel: str, start: date, end: date) -> bool:
        first, last = self.dates[channel]
        return first <= start.isoformat() and end.isoformat() <= last

    def sales(self, channel: str, start: date, end: date, *, country: str | None = None,
              category: str | None = None) -> float | None:
        """One channel's sales in dollars from ``start`` to ``end`` (both included), or None."""
        if not self.covers(channel, start, end):
            return None
        sql = (f"SELECT SUM(f.SalesAmount) FROM {CHANNEL_TABLES[channel]} f "
               "JOIN DimSalesTerritory t ON t.SalesTerritoryKey = f.SalesTerritoryKey "
               "JOIN DimProduct p ON p.ProductKey = f.ProductKey "
               "LEFT JOIN DimProductSubcategory s ON s.ProductSubcategoryKey = p.ProductSubcategoryKey "
               "LEFT JOIN DimProductCategory c ON c.ProductCategoryKey = s.ProductCategoryKey "
               f"WHERE substr(f.OrderDate, 1, 10) BETWEEN '{start.isoformat()}' AND '{end.isoformat()}'")
        filters = {"t.SalesTerritoryCountry": country, "c.EnglishProductCategoryName": category}
        for column, wanted in filters.items():
            if wanted:
                sql += f" AND {column} = {sql_literal(wanted)}"
        return run_query(self.db, sql).rows[0][0]


def _rows(db: Path, sql: str) -> list[dict[str, Any]]:
    found = run_query(db, sql, row_cap=MOST_ROWS)
    return [dict(zip(found.columns, row, strict=True)) for row in found.rows]


@lru_cache(maxsize=2)
def load(db: Path) -> OurNumbers:
    """Prices, names and the dates each channel covers. Read once per process."""
    ours = OurNumbers(Path(db))
    for row in _rows(db, "SELECT ProductAlternateKey, EnglishProductName, ModelName, ListPrice, "
                         "DealerPrice, StandardCost FROM DimProduct WHERE ProductAlternateKey <> ''"):
        ours.add_product(row)
    for row in _rows(db, "SELECT DISTINCT SalesTerritoryCountry AS name FROM DimSalesTerritory "
                         "WHERE SalesTerritoryCountry <> 'NA'"):
        ours.countries[plain(row["name"])] = row["name"]
    for row in _rows(db, "SELECT EnglishProductCategoryName AS name FROM DimProductCategory"):
        ours.categories[plain(row["name"])] = row["name"]
    for channel, table in CHANNEL_TABLES.items():
        (days,) = _rows(db, f"SELECT MIN(OrderDate) AS first, MAX(OrderDate) AS last FROM {table}")
        ours.dates[channel] = (str(days["first"])[:10], str(days["last"])[:10])
    return ours
