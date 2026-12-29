"""Governed dimensions and time groupings: "Sales by category by year" (dev, 9 Dec 2026).

The bug: the bare word "category" was linked by column name to the only *Category column
whose other name parts were its own table's (DimPromotion.EnglishPromotionCategory), and
"by year" was counted as understood but never told to the SQL writer. The answer came back
grouped by promotion category, with no year, and with raw digits ("102335515").

The fix is in code, not in the prompt: ``dimensions:`` in specs/metrics.yaml says what a
group-by word means; ``timeframe.time_grain`` turns "by year" into a fixed SQL expression the
SQL is checked to contain; the model's checked sentence gets thousands separators from code.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from test_chat import Scripted

from agentic_reporting.agents.sales_chat.chat import ask, with_separators
from agentic_reporting.agents.sales_chat.sql_writer import (
    add_time_grain,
    drop_unasked_limit,
    metric_expressions,
    missing_requirements,
    user_message,
)
from agentic_reporting.agents.sales_chat.timeframe import time_grain
from agentic_reporting.core.providers.fake import FactsFakeProvider
from agentic_reporting.data.schema_graph import (
    DEFAULT_METRICS,
    Dimension,
    build_schema_graph,
    link,
    load_dimensions,
)

SCHEMA = """
CREATE TABLE DimProductCategory (ProductCategoryKey INTEGER PRIMARY KEY,
  EnglishProductCategoryName TEXT);
CREATE TABLE DimProductSubcategory (ProductSubcategoryKey INTEGER PRIMARY KEY,
  EnglishProductSubcategoryName TEXT,
  ProductCategoryKey INTEGER REFERENCES DimProductCategory(ProductCategoryKey));
CREATE TABLE DimProduct (ProductKey INTEGER PRIMARY KEY, EnglishProductName TEXT, ModelName TEXT,
  Color TEXT,
  ProductSubcategoryKey INTEGER REFERENCES DimProductSubcategory(ProductSubcategoryKey));
CREATE TABLE DimPromotion (PromotionKey INTEGER PRIMARY KEY, EnglishPromotionName TEXT,
  EnglishPromotionType TEXT, EnglishPromotionCategory TEXT);
CREATE TABLE DimSalesTerritory (SalesTerritoryKey INTEGER PRIMARY KEY, SalesTerritoryRegion TEXT);
CREATE TABLE FactInternetSales (ProductKey INTEGER REFERENCES DimProduct(ProductKey),
  PromotionKey INTEGER REFERENCES DimPromotion(PromotionKey),
  SalesTerritoryKey INTEGER REFERENCES DimSalesTerritory(SalesTerritoryKey),
  SalesOrderNumber TEXT, OrderQuantity INTEGER, SalesAmount REAL, TotalProductCost REAL,
  OrderDate TEXT);
CREATE TABLE FactResellerSales (ProductKey INTEGER REFERENCES DimProduct(ProductKey),
  PromotionKey INTEGER REFERENCES DimPromotion(PromotionKey),
  SalesTerritoryKey INTEGER REFERENCES DimSalesTerritory(SalesTerritoryKey),
  SalesOrderNumber TEXT, OrderQuantity INTEGER, SalesAmount REAL, TotalProductCost REAL,
  OrderDate TEXT);
INSERT INTO DimProductCategory VALUES (1,'Bikes'),(2,'Accessories');
INSERT INTO DimProductSubcategory VALUES (1,'Mountain Bikes',1),(2,'Helmets',2);
INSERT INTO DimProduct VALUES (1,'Mountain-200 Black, 38','Mountain-200','Black',1),
  (2,'Sport-100 Helmet, Red','Sport-100','Red',2);
INSERT INTO DimPromotion VALUES (1,'No Discount','No Discount','No Discount'),
  (2,'Volume Discount 11 to 14','Volume Discount','Reseller');
INSERT INTO DimSalesTerritory VALUES (1,'Northwest');
INSERT INTO FactInternetSales VALUES (1,1,1,'SO1',1,2000000.0,1500000.0,'2012-03-01'),
  (2,1,1,'SO2',1,35000.0,20000.0,'2012-06-01'), (1,1,1,'SO3',1,3000000.0,2000000.0,'2013-02-01'),
  (2,1,1,'SO4',1,45000.0,30000.0,'2013-12-31');
INSERT INTO FactResellerSales VALUES (1,2,1,'SO9',5,1200000.0,900000.0,'2013-11-29');
CREATE VIEW FactSales AS
  SELECT 'Internet' AS Channel, ProductKey, PromotionKey, SalesTerritoryKey, SalesOrderNumber,
         OrderQuantity, SalesAmount, TotalProductCost, OrderDate FROM FactInternetSales
  UNION ALL
  SELECT 'Reseller' AS Channel, ProductKey, PromotionKey, SalesTerritoryKey, SalesOrderNumber,
         OrderQuantity, SalesAmount, TotalProductCost, OrderDate FROM FactResellerSales;
"""

Q = "Sales by category by year"
SALES = "ROUND(SUM(FactSales.SalesAmount), 2) AS total_sales"
PATH = ("FROM FactSales JOIN DimProduct ON FactSales.ProductKey = DimProduct.ProductKey "
        "JOIN DimProductSubcategory ON DimProduct.ProductSubcategoryKey = "
        "DimProductSubcategory.ProductSubcategoryKey JOIN DimProductCategory ON "
        "DimProductSubcategory.ProductCategoryKey = DimProductCategory.ProductCategoryKey")
BY_CATEGORY_YEAR = (f"SELECT DimProductCategory.EnglishProductCategoryName, "
                    f"substr(FactSales.OrderDate, 1, 4) AS year, {SALES} {PATH} "
                    "GROUP BY 1, 2 ORDER BY 1, 2")
BY_CATEGORY_ONLY = (f"SELECT DimProductCategory.EnglishProductCategoryName, {SALES} {PATH} "
                    "GROUP BY 1")


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "dims.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()
    return path


def _link(db: Path, q: str):
    return link(q, build_schema_graph(db))


# --- the governed dimensions -------------------------------------------------------------

def test_a_bare_category_is_the_product_category_not_the_promotion(db: Path) -> None:
    lr = _link(db, Q)
    assert lr.metrics[0] == "total_sales"
    assert [d["column"] for d in lr.dimensions] == ["DimProductCategory.EnglishProductCategoryName"]
    assert "DimPromotion" not in lr.tables
    assert "DimPromotion.EnglishPromotionCategory" not in lr.columns
    assert lr.tables == ["FactSales", "DimProduct", "DimProductSubcategory", "DimProductCategory"]
    assert lr.unexplained == [] and lr.unreachable == []
    assert lr.subset()["group_by"] == ["DimProductCategory.EnglishProductCategoryName"]


def test_tables_only_on_the_join_path_offer_no_label_columns(db: Path) -> None:
    """Product, model and subcategory names would invite grouping by the wrong level."""
    cols = _link(db, Q).columns
    for c in ("DimProduct.EnglishProductName", "DimProduct.ModelName",
              "DimProductSubcategory.EnglishProductSubcategoryName"):
        assert c not in cols


def test_the_longer_phrase_wins_promotion_category(db: Path) -> None:
    lr = _link(db, "Sales by promotion category")
    assert [d["column"] for d in lr.dimensions] == ["DimPromotion.EnglishPromotionCategory"]
    assert "DimProductCategory" not in lr.tables and lr.unexplained == []


@pytest.mark.parametrize("q, column", [
    ("Sales by product category", "DimProductCategory.EnglishProductCategoryName"),
    ("Internet sales by category", "DimProductCategory.EnglishProductCategoryName"),
    ("Sales by subcategory", "DimProductSubcategory.EnglishProductSubcategoryName"),
    ("Sales by sub-category", "DimProductSubcategory.EnglishProductSubcategoryName"),
    ("Sales by colour", "DimProduct.Color"),
    ("Sales by color", "DimProduct.Color"),
    ("Sales by promotion type", "DimPromotion.EnglishPromotionType"),
])
def test_dimension_words(db: Path, q: str, column: str) -> None:
    lr = _link(db, q)
    assert [d["column"] for d in lr.dimensions] == [column]
    assert column in lr.columns and lr.unexplained == [] and lr.unreachable == []


def test_a_dimension_phrase_must_be_one_run_of_words(db: Path) -> None:
    """"product sales by promotion category" is not "product category" with a gap."""
    lr = _link(db, "Product sales by promotion category")
    assert [d["column"] for d in lr.dimensions] == ["DimPromotion.EnglishPromotionCategory"]


def test_the_spec_loads_and_a_missing_column_is_dropped(tmp_path: Path) -> None:
    dims = load_dimensions(DEFAULT_METRICS)
    assert dims[0].column == "DimProductCategory.EnglishProductCategoryName"
    assert "category" in dims[0].synonyms
    with pytest.raises(ValidationError):
        Dimension(column="NoTable", label="x", synonyms=["x"])
    other = tmp_path / "other.sqlite"
    sqlite3.connect(other).executescript("CREATE TABLE t (a TEXT);")
    assert build_schema_graph(other).graph["dimensions"] == []


# --- the time grouping -------------------------------------------------------------------

@pytest.mark.parametrize("q, unit", [
    ("Sales by category by year", "year"),
    ("sales per month in 2013", "month"),
    ("Sales for each quarter", "quarter"),
    ("sales by calendar year", "year"),
    ("orders every week", "week"),
    ("sales by day last month", "day"),
    ("Sales by years", "year"),
    ("Monthly sales by category in 2013", "month"),
    ("annual profit by region", "year"),
    ("Quarterly orders", "quarter"),
])
def test_time_grain_words(q: str, unit: str) -> None:
    g = time_grain(q)
    assert g is not None and g.unit == unit


@pytest.mark.parametrize("q", ["sales this year", "sales in 2013", "sales last 3 months",
                               "average monthly sales by region", "avg monthly orders",
                               "monthly change in revenue", "this month vs last month"])
def test_no_time_grain(q: str) -> None:
    assert time_grain(q) is None


def test_the_grain_must_be_in_the_sql(db: Path) -> None:
    lr = _link(db, Q)
    lr.time_grain = time_grain(Q).to_dict("FactSales.OrderDate")
    assert lr.subset()["group_by_time"] == {
        "select": "substr(FactSales.OrderDate, 1, 4) AS year",
        "group_by": "substr(FactSales.OrderDate, 1, 4)"}
    assert missing_requirements(BY_CATEGORY_YEAR, lr) == []
    aliased = ("SELECT c.EnglishProductCategoryName, SUBSTR( f.OrderDate ,1,4) AS yr, "
               "SUM(f.SalesAmount) FROM FactSales f GROUP BY 1, 2")
    assert missing_requirements(aliased, lr) == []
    assert missing_requirements(BY_CATEGORY_ONLY, lr)[0].startswith("group by year")
    strf = BY_CATEGORY_YEAR.replace("substr(FactSales.OrderDate, 1, 4)",
                                    "strftime('%Y', FactSales.OrderDate)")
    assert missing_requirements(strf, lr)                    # not the governed expression
    no_group = BY_CATEGORY_YEAR.split(" GROUP BY")[0]
    assert missing_requirements(no_group, lr)                # in SELECT but not grouped


# --- end to end ----------------------------------------------------------------------------

ROWS = [["Accessories", "2012", 35000.0], ["Accessories", "2013", 45000.0],
        ["Bikes", "2012", 2000000.0], ["Bikes", "2013", 4200000.0]]
# What gemma-3-12b wrote on dev for "Sales by category by year", twice (9 Dec 2026): the metric
# by its name and a "year" that is no column.
GEMMA = (f"SELECT DimProductCategory.EnglishProductCategoryName, total_sales, year {PATH} "
         "GROUP BY DimProductCategory.EnglishProductCategoryName, year")


def test_sales_by_category_by_year_end_to_end(db: Path) -> None:
    """The dev question, the model's SQL as written: rows (category, year, sales)."""
    p = Scripted(BY_CATEGORY_YEAR, metric="total_sales")
    a = ask(Q, db, p, FactsFakeProvider())
    assert a.status == "answered", a.text
    assert not a.sql_repaired and len(p.calls) == 1
    assert a.columns == ["EnglishProductCategoryName", "year", "total_sales"]
    assert a.rows == ROWS
    first = p.calls[0]["messages"][0]["content"]
    assert '"group_by_time"' in first and "substr(FactSales.OrderDate, 1, 4)" in first
    assert "EnglishPromotionCategory" not in user_message(Q, _link(db, Q))
    sources = {(u["words"], u["source"]) for u in a.understood}
    assert ("category", "governed dimension") in sources and ("by year", "time rule") in sources
    assert any("'category' read as product category" in s for s in a.assumptions)
    assert a.answer_mode == "model" and a.check["ok"]
    assert not re.search(r"\d{5,}", a.text), a.text            # 4,200,000, never 4200000


@pytest.mark.parametrize("sql", [BY_CATEGORY_ONLY, GEMMA])
def test_code_adds_the_year_the_model_left_out(db: Path, sql: str) -> None:
    """No repair turn: the grouping and the metric are decided in code, so code writes them."""
    p = Scripted(sql, metric="total_sales")
    a = ask(Q, db, p, FactsFakeProvider())
    assert a.status == "answered", a.text
    assert len(p.calls) == 1 and not a.sql_repaired and a.first_sql == sql
    assert sorted(a.rows) == ROWS
    assert a.columns == ["EnglishProductCategoryName", "year", "total_sales"]
    assert any("code added the year grouping" in s for s in a.assumptions)


def test_a_year_code_cannot_add_is_refused_after_one_repair(db: Path) -> None:
    """A WITH query is not taken apart by code: the repair turn, then a refusal."""
    cte = f"WITH t AS ({BY_CATEGORY_ONLY}) SELECT * FROM t"
    a = ask(Q, db, Scripted(cte, metric="total_sales"), FactsFakeProvider())
    assert a.status == "refused" and "group by year" in a.text


@pytest.mark.parametrize("q", ["Sales by product category by year",
                               "Sales by category per year in 2012 and 2013"])
def test_more_ways_to_ask(db: Path, q: str) -> None:
    where = " WHERE FactSales.OrderDate BETWEEN '2012-01-01' AND '2013-12-31'" \
        if "2012" in q else ""
    sql = f"SELECT DimProductCategory.EnglishProductCategoryName, {SALES} {PATH}{where} GROUP BY 1"
    a = ask(q, db, Scripted(sql, metric="total_sales"), FactsFakeProvider())
    assert a.status == "answered", a.text
    assert sorted(a.rows) == ROWS


def test_monthly_sales_by_category_in_2013(db: Path) -> None:
    """"Monthly" is the grain month, "in 2013" the range: (category, month, sales)."""
    sql = (f"SELECT DimProductCategory.EnglishProductCategoryName, {SALES} {PATH} WHERE "
           "FactSales.OrderDate BETWEEN '2013-01-01' AND '2013-12-31' GROUP BY 1")
    a = ask("Monthly sales by category in 2013", db, Scripted(sql, metric="total_sales"),
            FactsFakeProvider())
    assert a.status == "answered", a.text
    assert a.columns == ["EnglishProductCategoryName", "month", "total_sales"]
    assert sorted(a.rows) == [["Accessories", "2013-12", 45000.0], ["Bikes", "2013-02", 3000000.0],
                              ["Bikes", "2013-11", 1200000.0]]
    assert a.time_range["start"] == "2013-01-01" and a.check["ok"]
    sources = {(u["words"], u["source"]) for u in a.understood}
    assert ("category", "governed dimension") in sources and ("monthly", "time rule") in sources


@pytest.mark.parametrize("sql, want", [
    # the period goes after the names; positions after it move one place right
    ("SELECT c.Name, ROUND(SUM(f.SalesAmount), 2) AS total_sales FROM FactSales f GROUP BY 1 "
     "ORDER BY 2 DESC LIMIT 5",
     "SELECT c.Name, substr(FactSales.OrderDate, 1, 4) AS year, ROUND(SUM(f.SalesAmount), 2) "
     "AS total_sales FROM FactSales f GROUP BY 1, substr(FactSales.OrderDate, 1, 4) "
     "ORDER BY 3 DESC LIMIT 5"),
    # a total becomes a total per year
    ("SELECT ROUND(SUM(FactSales.SalesAmount), 2) AS total_sales FROM FactSales "
     "WHERE FactSales.OrderDate BETWEEN '2012-01-01' AND '2013-12-31'",
     "SELECT substr(FactSales.OrderDate, 1, 4) AS year, ROUND(SUM(FactSales.SalesAmount), 2) "
     "AS total_sales FROM FactSales WHERE FactSales.OrderDate BETWEEN '2012-01-01' AND "
     "'2013-12-31' GROUP BY substr(FactSales.OrderDate, 1, 4)"),
    # already grouped by alias or position: unchanged
    (BY_CATEGORY_YEAR, BY_CATEGORY_YEAR),
    ("SELECT strftime('%Y', x) AS y, substr(FactSales.OrderDate,1,4) AS year, SUM(a) FROM "
     "FactSales GROUP BY year", None),
])
def test_add_time_grain(sql: str, want: str | None) -> None:
    tg = time_grain("by year").to_dict("FactSales.OrderDate")
    out, fixes = add_time_grain(sql, tg)
    assert out == (want or sql)
    assert bool(fixes) == (want is not None and want != sql)


def test_add_time_grain_leaves_what_it_cannot_read() -> None:
    tg = time_grain("by year").to_dict("FactSales.OrderDate")
    for sql in ("WITH t AS (SELECT 1) SELECT * FROM t",
                "SELECT a FROM (SELECT a FROM t)",
                "SELECT c.Name, SUM(x) FROM t",          # ungrouped name: not ours to guess
                "SELECT 'GROUP BY, year' AS s, SUM(x) FROM t UNION SELECT 1, 2"):
        assert add_time_grain(sql, tg) == (sql, [])


def test_metric_expressions(db: Path) -> None:
    lr = _link(db, Q)
    out, fixes = metric_expressions(GEMMA, lr)
    assert "ROUND(SUM(FactSales.SalesAmount), 2) AS total_sales" in out
    assert fixes == ["ROUND(SUM(FactSales.SalesAmount), 2) AS total_sales"]
    assert metric_expressions(BY_CATEGORY_YEAR, lr) == (BY_CATEGORY_YEAR, [])


def test_two_periods_do_not_take_a_time_grain(db: Path) -> None:
    sql = (f"SELECT DimProductCategory.EnglishProductCategoryName, {SALES} {PATH} WHERE "
           "FactSales.OrderDate BETWEEN '2013-01-01' AND '2013-12-31' GROUP BY 1")
    a = ask("Sales by category by month in 2013 vs last year", db,
            Scripted(sql, metric="total_sales"), FactsFakeProvider())
    assert a.compare is not None
    assert any("'by month' not applied" in s for s in a.assumptions)


# --- numbers in the model's sentence -----------------------------------------------------

class RawDigits(FactsFakeProvider):
    """Writes every number without separators, the way gemma did on dev."""

    def alter(self, text: str, messages: list[dict[str, Any]]) -> str:
        return re.sub(r"(?<=\d),(?=\d{3})", "", text)


def test_the_model_sentence_gets_separators_from_code(db: Path) -> None:
    a = ask(Q, db, Scripted(BY_CATEGORY_YEAR, metric="total_sales"), RawDigits())
    assert a.answer_mode == "model" and a.check["ok"]
    assert "4,200,000" in a.text and "4200000" not in a.text


def test_with_separators() -> None:
    text = "No Discount category sales were 102335515, while Reseller category sales were 7473759."
    assert with_separators(text, []) == ("No Discount category sales were 102,335,515, while "
                                         "Reseller category sales were 7,473,759.")
    assert with_separators("Bikes in 2013: 1234567.25 and 999.", [2013]) == \
        "Bikes in 2013: 1,234,567.25 and 999."
    assert with_separators("already 1,234,567.5", []) == "already 1,234,567.5"
    assert with_separators("Discount-2002 sold 12345", [], names=["Discount-2002"]) == \
        "Discount-2002 sold 12,345"
    assert with_separators("Promo 20021 sold 5", [], names=["Promo 20021"]) == "Promo 20021 sold 5"
    assert with_separators("down -102335515 or 12.5%", []) == "down -102335515 or 12.5%"


def test_a_breakdown_keeps_every_row(db: Path) -> None:
    """gemma on dev wrote "ORDER BY year DESC LIMIT 1" for "Sales by category by year"."""
    sql = BY_CATEGORY_YEAR + " DESC LIMIT 1"
    a = ask(Q, db, Scripted(sql, metric="total_sales"), FactsFakeProvider())
    assert a.status == "answered" and len(a.rows) == 4 and "LIMIT" not in a.sql
    assert any("code removed LIMIT 1" in s for s in a.assumptions)


@pytest.mark.parametrize("q, kept", [
    ("Sales by category by year", False),
    ("Top 2 categories by sales by year", True),
    ("Which category had the highest sales by year", True),
])
def test_drop_unasked_limit(q: str, kept: bool) -> None:
    sql = "SELECT a, SUM(b) AS s FROM t GROUP BY 1 ORDER BY 2 DESC LIMIT 2"
    out, fixes = drop_unasked_limit(sql, q)
    assert (out == sql) is kept and bool(fixes) is not kept
    if not kept:
        assert out == "SELECT a, SUM(b) AS s FROM t GROUP BY 1 ORDER BY 2 DESC"
