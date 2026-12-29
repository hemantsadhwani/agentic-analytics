"""Defect d of the red-team build (ADR-0034): a comparison dropped every row that had a value
only in the EARLIER period.

"Total sales by product subcategory in 2013 vs the previous year": seven subcategories sold in 2012 and
not in 2013 (Wheels 609,914.26, Tights 183,355.36, ...; 1,101,164.44 in all). The answer's
table showed none of them, so its earlier column added up to less than 2012's sales and the
whole fall was missing. The records name three defects and say "and three more" once; this is
the only other fault the 15 Dec spike wrote down (plan change C1), so it is fixed here.

Needs samples/adventureworks.sqlite; skipped without it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agentic_reporting.agents.sales_chat import chat
from agentic_reporting.core.providers.fake import FactsFakeProvider, FakeSQLProvider, question_key
from agentic_reporting.data.query import run_query

DB = Path(__file__).resolve().parent.parent / "samples" / "adventureworks.sqlite"
pytestmark = pytest.mark.skipif(not DB.is_file(), reason="needs samples/adventureworks.sqlite")

BY_SUBCATEGORY = (
    "SELECT DimProductSubcategory.EnglishProductSubcategoryName, "
    "ROUND(SUM(FactSales.SalesAmount), 2) AS total_sales FROM FactSales "
    "JOIN DimProduct ON FactSales.ProductKey = DimProduct.ProductKey "
    "JOIN DimProductSubcategory ON DimProduct.ProductSubcategoryKey = "
    "DimProductSubcategory.ProductSubcategoryKey "
    "WHERE FactSales.OrderDate BETWEEN '{0}' AND '{1}' GROUP BY 1")
TOTAL = "SELECT ROUND(SUM(SalesAmount), 2) FROM FactSales WHERE OrderDate BETWEEN '{0}' AND '{1}'"


def ask(question: str, sql: str) -> chat.ChatAnswer:
    writer = FakeSQLProvider(extra={question_key(question): (sql, ["total_sales"])})
    return chat.ask(question, DB, writer, FactsFakeProvider())


def test_the_earlier_column_adds_up_to_the_earlier_periods_sales():
    q = "total sales by product subcategory in 2013 vs the previous year"
    a = ask(q, BY_SUBCATEGORY.format("2013-01-01", "2013-12-31"))
    assert a.status == "answered", a.text
    then = a.compare["second_range"]
    whole = run_query(DB, TOTAL.format(then["start"], then["end"])).rows[0][0]
    earlier = a.columns.index("total_sales_earlier")
    assert sum(r[earlier] or 0 for r in a.rows) == pytest.approx(whole, abs=0.05)
    gone = [r for r in a.rows if r[a.columns.index("total_sales")] is None]
    assert {r[0] for r in gone} >= {"Wheels", "Tights", "Forks"}
    assert all(r[a.columns.index("change")] is None for r in gone)
    assert any("only in the earlier period" in s for s in a.assumptions)


def test_a_top_n_question_keeps_only_its_own_rows():
    q = "top 3 product subcategories by total sales in 2013 vs the previous year"
    a = ask(q, BY_SUBCATEGORY.format("2013-01-01", "2013-12-31") + " ORDER BY 2 DESC LIMIT 3")
    assert a.status == "answered", a.text
    assert len(a.rows) == 3 and all(r[1] is not None for r in a.rows)
