"""Our own prices and sales, read from the sales data for the clash check (ADR-0048). No model.

    ours = load("samples/adventureworks.sqlite")
    ours.prices["bk-m68b-38"]["list price"]            # {2294.99}
    ours.sales("internet", start, end, country="France")   # dollars, or None when we cannot say

``None`` means "we cannot say", never "zero": a period our data does not cover from its first day to its
last, or one without a single sale.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

from agentic_reporting.data import connect_ro

PRICE_COLUMNS = {"list price": "ListPrice", "dealer price": "DealerPrice", "standard cost": "StandardCost"}
CHANNEL_TABLES = {"internet": "FactInternetSales", "reseller": "FactResellerSales"}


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
               "WHERE substr(f.OrderDate, 1, 10) BETWEEN ? AND ?")
        values = [start.isoformat(), end.isoformat()]
        filters = {"t.SalesTerritoryCountry": country, "c.EnglishProductCategoryName": category}
        for column, wanted in filters.items():
            if wanted:
                sql += f" AND {column} = ?"
                values.append(wanted)
        conn = connect_ro(self.db)
        try:
            return conn.execute(sql, values).fetchone()[0]
        finally:
            conn.close()


def _rows(conn: Any, sql: str) -> list[dict[str, Any]]:
    cursor = conn.execute(sql)
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


@lru_cache(maxsize=2)
def load(db: Path) -> OurNumbers:
    """Prices, names and the dates each channel covers. Read once per process."""
    ours = OurNumbers(Path(db))
    conn = connect_ro(db)
    try:
        for row in _rows(conn, "SELECT ProductAlternateKey, EnglishProductName, ModelName, ListPrice, "
                               "DealerPrice, StandardCost FROM DimProduct WHERE ProductAlternateKey <> ''"):
            ours.add_product(row)
        for row in _rows(conn, "SELECT DISTINCT SalesTerritoryCountry AS name FROM DimSalesTerritory "
                               "WHERE SalesTerritoryCountry <> 'NA'"):
            ours.countries[plain(row["name"])] = row["name"]
        for row in _rows(conn, "SELECT EnglishProductCategoryName AS name FROM DimProductCategory"):
            ours.categories[plain(row["name"])] = row["name"]
        for channel, table in CHANNEL_TABLES.items():
            first, last = conn.execute(f"SELECT MIN(OrderDate), MAX(OrderDate) FROM {table}").fetchone()
            ours.dates[channel] = (str(first)[:10], str(last)[:10])
    finally:
        conn.close()
    return ours
