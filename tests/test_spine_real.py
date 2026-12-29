"""The ontology spine on the real AdventureWorks sample (ADR-0014).

Skipped, with the reason, when ``samples/adventureworks.sqlite`` is not built (it is
git-ignored) or was built before the ``FactSales`` view existed. The forecast tests that
need no download run on the synthetic warehouse instead.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd
import pytest
from forecasting_synth import build as build_synth

from agentic_reporting.data.query import run_query
from agentic_reporting.data.schema_graph import load_metrics
from forecasting.panel import SQL_PATH, load_panel

DB = Path(__file__).resolve().parent.parent / "samples" / "adventureworks.sqlite"


def _has_view() -> bool:
    if not DB.is_file():
        return False
    with sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True) as conn:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'view' AND name = "
                            "'FactSales'").fetchone() is not None


needs_view = pytest.mark.skipif(
    not _has_view(), reason="samples/adventureworks.sqlite or its FactSales view is not present "
    "(python samples/load_adventureworks.py, or python -m samples.load_adventureworks --views-only)")

# The demand SQL before ADR-0014: its own UNION of the two fact tables. Kept here as the
# reference the new SQL (which reads FactSales) must equal, row for row.
OLD_DEMAND_SQL = """WITH sales AS (
    SELECT 'internet' AS channel, ProductKey, SalesTerritoryKey, OrderQuantity, OrderDate
    FROM FactInternetSales
    UNION ALL
    SELECT 'reseller' AS channel, ProductKey, SalesTerritoryKey, OrderQuantity, OrderDate
    FROM FactResellerSales
)
SELECT
    substr(s.OrderDate, 1, 7)       AS period,
    s.channel                       AS channel,
    c.EnglishProductCategoryName    AS category,
    t.SalesTerritoryRegion          AS territory,
    SUM(s.OrderQuantity)            AS units
FROM sales AS s
JOIN DimProduct AS p             ON p.ProductKey = s.ProductKey
JOIN DimProductSubcategory AS sc ON sc.ProductSubcategoryKey = p.ProductSubcategoryKey
JOIN DimProductCategory AS c     ON c.ProductCategoryKey = sc.ProductCategoryKey
JOIN DimSalesTerritory AS t      ON t.SalesTerritoryKey = s.SalesTerritoryKey
GROUP BY period, channel, category, territory
ORDER BY period, channel, category, territory"""


def _same_rows(db: Path) -> None:
    new = run_query(db, SQL_PATH.read_text(encoding="utf-8"), row_cap=1_000_000)
    old = run_query(db, OLD_DEMAND_SQL, row_cap=1_000_000)
    assert new.columns == old.columns and new.rows == old.rows and len(new.rows) > 0


def test_demand_sql_on_the_view_equals_the_old_union_synthetic(tmp_path: Path) -> None:
    _same_rows(build_synth(tmp_path / "synth.sqlite"))


@needs_view
def test_demand_sql_on_the_view_equals_the_old_union_real() -> None:
    _same_rows(DB)


@needs_view
def test_the_view_is_exactly_the_two_fact_tables() -> None:
    per_view = run_query(DB, "SELECT Channel, COUNT(*), ROUND(SUM(SalesAmount), 2), "
                             "SUM(OrderQuantity) FROM FactSales GROUP BY 1 ORDER BY 1").rows
    base = [run_query(DB, f"SELECT '{ch}', COUNT(*), ROUND(SUM(SalesAmount), 2), "
                          f"SUM(OrderQuantity) FROM {t}").rows[0]
            for ch, t in (("Internet", "FactInternetSales"), ("Reseller", "FactResellerSales"))]
    assert per_view == base


@needs_view
def test_panel_units_equal_the_governed_total_units_metric() -> None:
    panel, last = load_panel(DB)
    expr = next(m.expression for m in load_metrics() if m.name == "total_units")
    end = (pd.Period(last, "M").end_time.date()).isoformat()
    sql = (f"SELECT {expr} FROM FactSales WHERE FactSales.OrderDate BETWEEN "
           f"'{panel['period'].min()}-01' AND '{end}'")
    assert int(panel["units"].sum()) == run_query(DB, sql).rows[0][0]


@needs_view
def test_flagship_question_from_the_cli(capsys) -> None:
    from agentic_reporting.agents.sales_chat.chat import main
    code = main(["--db", str(DB), "--audit", "", "--docs", "off",
                 "What was the profit on Mountain Bikes this quarter vs last year?"])
    out = capsys.readouterr().out
    hand = {}
    for label, (a, b) in {"now": ("2013-10-01", "2013-11-29"),
                          "before": ("2012-10-01", "2012-11-29")}.items():
        total = 0.0                                  # by hand, from the two base tables
        for t in ("FactInternetSales", "FactResellerSales"):
            total += run_query(DB, f"SELECT SUM(f.SalesAmount - f.TotalProductCost) FROM {t} f "
                                   "JOIN DimProduct p ON p.ProductKey = f.ProductKey "
                                   "JOIN DimProductSubcategory s ON s.ProductSubcategoryKey = "
                                   "p.ProductSubcategoryKey WHERE s.EnglishProductSubcategoryName"
                                   f" = 'Mountain Bikes' AND f.OrderDate BETWEEN '{a}' AND "
                                   f"'{b}'").rows[0][0]
        hand[label] = round(total, 2)
    assert code == 0 and hand == {"now": 652009.08, "before": 371726.62}
    assert ("Mountain Bikes: Total gross margin (USD) 652,009.1 from 2013-10-01 to 2013-11-29; "
            "371,726.6 from 2012-10-01 to 2012-11-29; change +280,282.5 (+75.4%).") in out
