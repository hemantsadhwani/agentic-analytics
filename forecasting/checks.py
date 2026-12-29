"""Data checks on the panel before any model sees it. Plain functions, no framework.

Each check returns a ``CheckResult`` (name, ok, detail). The pipeline runs them all and stops
with a clear error if any fails: a model trained on a broken panel gives confident nonsense.

Two checks go back to the warehouse with their own, independent SQL:

* the panel total must equal ``SUM(OrderQuantity)`` over both fact tables for the same months
  (catches rows lost in a join, a wrong month filter, a double count);
* every sold unit must join to a product category and a sales territory (if not, those rows
  would silently drop out of the panel's join; this check says how many).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from agentic_reporting.data.query import run_query
from forecasting.panel import PANEL_COLUMNS, check_month

FACTS_SQL = """SELECT 'internet' AS channel, ProductKey, SalesTerritoryKey, OrderQuantity, OrderDate
    FROM FactInternetSales UNION ALL
    SELECT 'reseller' AS channel, ProductKey, SalesTerritoryKey, OrderQuantity, OrderDate
    FROM FactResellerSales"""


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str


def expected_columns(panel: pd.DataFrame) -> CheckResult:
    missing = [c for c in PANEL_COLUMNS if c not in panel.columns]
    return CheckResult("expected_columns", not missing,
                       f"missing {missing}" if missing else "all panel columns present")


def no_negative_units(panel: pd.DataFrame) -> CheckResult:
    bad = int((panel["units"] < 0).sum())
    return CheckResult("no_negative_units", bad == 0, f"{bad} rows with negative units")


def no_missing_months(panel: pd.DataFrame) -> CheckResult:
    """Inside every series, each month from its first to its last is present exactly once."""
    gaps = []
    for sid, rows in panel.groupby("series_id"):
        span = (rows["ds"].max().to_period("M") - rows["ds"].min().to_period("M")).n + 1
        if span != len(rows) or rows["ds"].duplicated().any():
            gaps.append(sid)
    detail = f"series with gaps or duplicates: {gaps}" if gaps else "no month missing in any series"
    return CheckResult("no_missing_months", not gaps, detail)


def _one_number(db: str | Path, sql: str) -> float:
    value = run_query(db, sql).rows[0][0]
    return float(value or 0.0)


def total_matches_warehouse(panel: pd.DataFrame, db: str | Path, first_month: str,
                            last_month: str) -> CheckResult:
    """The panel's total units equal an independent SUM over both fact tables."""
    first, last = check_month(first_month), check_month(last_month)   # validated: safe to inline
    sql = (f"SELECT SUM(OrderQuantity) FROM ({FACTS_SQL}) "
           f"WHERE substr(OrderDate, 1, 7) BETWEEN '{first}' AND '{last}'")
    warehouse, ours = _one_number(db, sql), float(panel["units"].sum())
    return CheckResult("total_matches_warehouse", abs(warehouse - ours) < 0.5,
                       f"panel {ours:,.0f} units, warehouse {warehouse:,.0f} units ({first}..{last})")


def every_sale_mapped(db: str | Path, first_month: str, last_month: str) -> CheckResult:
    """Units sold whose product has no category, or whose territory is unknown."""
    first, last = check_month(first_month), check_month(last_month)
    sql = (f"SELECT SUM(f.OrderQuantity) FROM ({FACTS_SQL}) AS f "
           "LEFT JOIN DimProduct AS p ON p.ProductKey = f.ProductKey "
           "LEFT JOIN DimProductSubcategory AS sc ON sc.ProductSubcategoryKey = p.ProductSubcategoryKey "
           "LEFT JOIN DimProductCategory AS c ON c.ProductCategoryKey = sc.ProductCategoryKey "
           "LEFT JOIN DimSalesTerritory AS t ON t.SalesTerritoryKey = f.SalesTerritoryKey "
           f"WHERE substr(f.OrderDate, 1, 7) BETWEEN '{first}' AND '{last}' "
           "AND (c.EnglishProductCategoryName IS NULL OR t.SalesTerritoryRegion IS NULL)")
    lost = _one_number(db, sql)
    return CheckResult("every_sale_mapped", lost == 0,
                       f"{lost:,.0f} units sold without a category or territory")


def last_month_is(panel: pd.DataFrame, expected: str) -> CheckResult:
    """Every series ends on the expected last month (the zero-fill reaches it)."""
    ends = sorted(panel.groupby("series_id")["period"].max().unique())
    return CheckResult("last_month_is_expected", ends == [expected],
                       f"series end on {ends}, expected {expected}")


def run_checks(panel: pd.DataFrame, db: str | Path, first_month: str,
               last_month: str) -> list[CheckResult]:
    if not expected_columns(panel).ok:
        return [expected_columns(panel)]
    return [expected_columns(panel), no_negative_units(panel), no_missing_months(panel),
            total_matches_warehouse(panel, db, first_month, last_month),
            every_sale_mapped(db, first_month, last_month), last_month_is(panel, last_month)]


def stop_on_failure(results: list[CheckResult]) -> None:
    failed = [r for r in results if not r.ok]
    if failed:
        lines = "; ".join(f"{r.name}: {r.detail}" for r in failed)
        raise RuntimeError(f"data checks failed, the pipeline stops: {lines}")
