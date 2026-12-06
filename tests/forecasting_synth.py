"""A tiny SYNTHETIC warehouse for the forecasting tests (same table and column names as
AdventureWorks), so no test needs the real sample file.

Two categories × two territories = four bottom series:

* ``Bikes|North``, ``Bikes|South``, ``Clothing|North``: sales from December 2010;
* ``Clothing|South``: sales only from December 2012 (12 months: ``too_short``);
* ``Bikes|South`` sells nothing in March 2012 (the zero-fill must make it 0, not missing);
* the internet channel runs to December 2013, the reseller channel to November 2013, so the
  last month present in both channels is ``2013-11`` (35 months from ``2011-01``).

Every number comes from a seeded generator: the same file every time.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

CATEGORIES = {1: "Bikes", 2: "Clothing"}
TERRITORIES = {1: "North", 2: "South"}
PRODUCTS = {10: 1, 20: 2, 99: None}       # product → category; 99 has no subcategory (never sold)
DDL = [
    "CREATE TABLE DimProductCategory (ProductCategoryKey INTEGER PRIMARY KEY, "
    "EnglishProductCategoryName TEXT)",
    "CREATE TABLE DimProductSubcategory (ProductSubcategoryKey INTEGER PRIMARY KEY, "
    "ProductCategoryKey INTEGER)",
    "CREATE TABLE DimProduct (ProductKey INTEGER PRIMARY KEY, ProductSubcategoryKey INTEGER)",
    "CREATE TABLE DimSalesTerritory (SalesTerritoryKey INTEGER PRIMARY KEY, SalesTerritoryRegion TEXT)",
    "CREATE TABLE FactInternetSales (ProductKey INTEGER, SalesTerritoryKey INTEGER, "
    "OrderQuantity INTEGER, OrderDate TEXT)",
    "CREATE TABLE FactResellerSales (ProductKey INTEGER, SalesTerritoryKey INTEGER, "
    "OrderQuantity INTEGER, OrderDate TEXT)",
    # The conformed view the demand SQL reads (the real one: samples/load_adventureworks.py).
    "CREATE VIEW FactSales AS SELECT 'Internet' AS Channel, ProductKey, SalesTerritoryKey, "
    "OrderQuantity, OrderDate FROM FactInternetSales UNION ALL SELECT 'Reseller' AS Channel, "
    "ProductKey, SalesTerritoryKey, OrderQuantity, OrderDate FROM FactResellerSales",
]


def _units(rng: np.random.Generator, month: pd.Timestamp, base: float) -> int:
    season = 1 + 0.3 * np.sin(2 * np.pi * month.month / 12)
    trend = 1 + 0.01 * ((month.year - 2011) * 12 + month.month)
    return max(0, int(round(base * season * trend + rng.normal(0, base * 0.1))))


def fact_rows(channel_end: str, seed: int) -> list[tuple[int, int, int, str]]:
    """(ProductKey, SalesTerritoryKey, OrderQuantity, OrderDate) for one channel."""
    rng = np.random.default_rng(seed)
    rows = []
    for month in pd.date_range("2010-12-01", f"{channel_end}-01", freq="MS"):
        for product, category in ((10, 1), (20, 2)):
            for territory in TERRITORIES:
                if (category, territory) == (2, 2) and month < pd.Timestamp("2012-12-01"):
                    continue
                if (category, territory) == (1, 2) and month == pd.Timestamp("2012-03-01"):
                    continue
                day = 29 if month.month == 12 and month.year == 2010 else 15
                base = 40.0 if category == 1 else 25.0
                rows.append((product, territory, _units(rng, month, base),
                             f"{month:%Y-%m}-{day:02d}"))
    return rows


def build(path: Path, unmapped_sale: bool = False) -> Path:
    """Write the synthetic warehouse. ``unmapped_sale`` adds 7 units of a product with no
    category, which the panel's join drops (the data checks must notice)."""
    conn = sqlite3.connect(path)
    for ddl in DDL:
        conn.execute(ddl)
    conn.executemany("INSERT INTO DimProductCategory VALUES (?, ?)", CATEGORIES.items())
    conn.executemany("INSERT INTO DimProductSubcategory VALUES (?, ?)", [(k, k) for k in CATEGORIES])
    conn.executemany("INSERT INTO DimProduct VALUES (?, ?)", PRODUCTS.items())
    conn.executemany("INSERT INTO DimSalesTerritory VALUES (?, ?)", TERRITORIES.items())
    conn.executemany("INSERT INTO FactInternetSales VALUES (?, ?, ?, ?)", fact_rows("2013-12", 1))
    conn.executemany("INSERT INTO FactResellerSales VALUES (?, ?, ?, ?)", fact_rows("2013-11", 2))
    if unmapped_sale:
        conn.execute("INSERT INTO FactResellerSales VALUES (99, 1, 7, '2012-06-15')")
    conn.commit()
    conn.close()
    return path


def panel_frame(n_series: int = 3, months: int = 30, seed: int = 0) -> pd.DataFrame:
    """A small in-memory panel (no SQL): ``series_id, category, territory, period, ds, units``."""
    rng = np.random.default_rng(seed)
    ds = pd.date_range("2011-01-01", periods=months, freq="MS")
    parts = []
    for i in range(n_series):
        category, territory = ("Bikes", "Clothing")[i % 2], f"T{i}"
        units = [_units(rng, d, 30.0 + 10 * i) for d in ds]
        parts.append(pd.DataFrame({"series_id": f"{category}|{territory}", "category": category,
                                   "territory": territory, "period": ds.strftime("%Y-%m"),
                                   "ds": ds, "units": np.asarray(units, dtype=float)}))
    return pd.concat(parts, ignore_index=True)
