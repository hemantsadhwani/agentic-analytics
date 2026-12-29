"""Write chat_questions_adventureworks.json: golden chatbot questions over AdventureWorks DW.

    python -m eval.datasets.golden.make_chat_golden      # needs samples/adventureworks.sqlite

Each answered question has hand-written ``reference_sql`` with the dates and values written
out (independent of the resolver and of any model), and ``expected`` = its result, rounded
to 4 dp. The chat eval re-runs every ``reference_sql`` and fails if it drifts from
``expected``. Other questions pin the expected behaviour: clarify, not_understood, refused.

A two-period question (ADR-0015) also has ``reference_sql_earlier``: hand-written SQL for the
second period, WITHOUT the first query's LIMIT, so the eval can look up the earlier value of
every row the first period returned. ``expected_compare`` pins the rule and the second range.
The bot never sees ``reference_sql_earlier``: it makes its second query by swapping dates.

Company totals (``total_*``) read the ``FactSales`` view, both channels. Its data is complete
through 2013-11-29 (reseller data stops there), so "this quarter" is 2013-10-01..2013-11-29.
"""

from __future__ import annotations

import json
from pathlib import Path

from agentic_reporting.data.query import run_query

ROOT = Path(__file__).resolve().parents[3]
DB = ROOT / "samples" / "adventureworks.sqlite"
OUT = Path(__file__).resolve().parent / "chat_questions_adventureworks.json"

FI = "FactInternetSales f"
FS = "FactSales f"
FR = "FactResellerSales f"
P = "JOIN DimProduct p ON f.ProductKey = p.ProductKey"
S = "JOIN DimProductSubcategory s ON p.ProductSubcategoryKey = s.ProductSubcategoryKey"
C = "JOIN DimProductCategory c ON s.ProductCategoryKey = c.ProductCategoryKey"
T = "JOIN DimSalesTerritory t ON f.SalesTerritoryKey = t.SalesTerritoryKey"


def between(a: str, b: str) -> str:
    return f"f.OrderDate BETWEEN '{a}' AND '{b}'"


Y2012, Y2013 = between("2012-01-01", "2012-12-31"), between("2013-01-01", "2013-12-31")
SUM = "ROUND(SUM(f.SalesAmount), 2) AS sales"
MARGIN = "ROUND(SUM(f.SalesAmount - f.TotalProductCost), 2) AS gross_margin"
MARGIN_PCT = ("ROUND(100.0 * SUM(f.SalesAmount - f.TotalProductCost) / SUM(f.SalesAmount), 1) "
              "AS margin_pct")
QTD, QTD_LY = ("2013-10-01", "2013-11-29"), ("2012-10-01", "2012-11-29")   # this quarter, a year back
MB = "s.EnglishProductSubcategoryName = 'Mountain Bikes'"
MB_FILTER = {"DimProductSubcategory.EnglishProductSubcategoryName": ["Mountain Bikes"]}
PSUB = ["FactSales", "DimProduct", "DimProductSubcategory"]


def profit_mb(a: str, b: str) -> str:
    return f"SELECT {MARGIN} FROM {FS} {P} {S} WHERE {MB} AND {between(a, b)}"


def compared(question: str, relation: str, earlier: tuple[str, str], earlier_sql: str,
             **kw: object) -> dict:
    """An answered two-period question: the second range and its own hand-written SQL."""
    return dict(question=question, **kw, expected_compare={"relation": relation,
                                                           "second": list(earlier)},
                reference_sql_earlier=earlier_sql)

ANSWERED = [
    dict(question="What were internet sales of Mountain-200 Black, 38 in the Northwest in the last 10 days?",
         expected_metric="internet_sales",
         expected_tables=["FactInternetSales", "DimProduct", "DimSalesTerritory"],
         expected_filters={"DimProduct.EnglishProductName": ["Mountain-200 Black, 38"],
                           "DimSalesTerritory.SalesTerritoryRegion": ["Northwest"]},
         expected_time=["2014-01-19", "2014-01-28"],
         note="the last 10 days of the data had no sales of this bike there: the answer must say so",
         reference_sql=f"SELECT {SUM} FROM {FI} {P} {T} WHERE p.EnglishProductName = "
                       f"'Mountain-200 Black, 38' AND t.SalesTerritoryRegion = 'Northwest' AND "
                       f"{between('2014-01-19', '2014-01-28')}"),
    dict(question="What were internet sales of Mountain-200 Black, 38 in the Northwest in 2013?",
         expected_metric="internet_sales",
         expected_tables=["FactInternetSales", "DimProduct", "DimSalesTerritory"],
         expected_filters={"DimProduct.EnglishProductName": ["Mountain-200 Black, 38"],
                           "DimSalesTerritory.SalesTerritoryRegion": ["Northwest"]},
         expected_time=["2013-01-01", "2013-12-31"],
         reference_sql=f"SELECT {SUM} FROM {FI} {P} {T} WHERE p.EnglishProductName = "
                       f"'Mountain-200 Black, 38' AND t.SalesTerritoryRegion = 'Northwest' AND {Y2013}"),
    dict(question="What were internet sales of Mountain-200 Black in 2013?",
         expected_metric="internet_sales", expected_tables=["FactInternetSales", "DimProduct"],
         expected_filters={"DimProduct.ModelName": ["Mountain-200"], "DimProduct.Color": ["Black"]},
         expected_time=["2013-01-01", "2013-12-31"],
         note="model + colour: three sizes, no single product row is named",
         reference_sql=f"SELECT {SUM} FROM {FI} {P} WHERE p.ModelName = 'Mountain-200' AND "
                       f"p.Color = 'Black' AND {Y2013}"),
    dict(question="Which product category had the highest reseller sales in 2013?",
         expected_metric="reseller_sales",
         expected_tables=["FactResellerSales", "DimProduct", "DimProductSubcategory",
                          "DimProductCategory"],
         expected_filters={}, expected_time=["2013-01-01", "2013-12-31"],
         reference_sql=f"SELECT c.EnglishProductCategoryName, {SUM} FROM {FR} {P} {S} {C} "
                       f"WHERE {Y2013} GROUP BY 1 ORDER BY 2 DESC LIMIT 1"),
    dict(question="Internet sales by sales territory group in Q3 2013",
         expected_metric="internet_sales", expected_tables=["FactInternetSales", "DimSalesTerritory"],
         expected_filters={}, expected_time=["2013-07-01", "2013-09-30"],
         reference_sql=f"SELECT t.SalesTerritoryGroup, {SUM} FROM {FI} {T} WHERE "
                       f"{between('2013-07-01', '2013-09-30')} GROUP BY 1"),
    dict(question="How many online orders included helmets in France and Germany in 2013?",
         expected_metric="internet_orders",
         expected_tables=["FactInternetSales", "DimProduct", "DimProductSubcategory",
                          "DimSalesTerritory"],
         expected_filters={"DimProductSubcategory.EnglishProductSubcategoryName": ["Helmets"],
                           "DimSalesTerritory.SalesTerritoryRegion": ["France", "Germany"]},
         expected_time=["2013-01-01", "2013-12-31"],
         reference_sql=f"SELECT COUNT(DISTINCT f.SalesOrderNumber) AS orders FROM {FI} {P} {S} {T} WHERE "
                       "s.EnglishProductSubcategoryName = 'Helmets' AND t.SalesTerritoryRegion "
                       f"IN ('France', 'Germany') AND {Y2013}"),
    dict(question="What was the internet gross margin of Road Bikes in 2012?",
         expected_metric="internet_gross_margin",
         expected_tables=["FactInternetSales", "DimProduct", "DimProductSubcategory"],
         expected_filters={"DimProductSubcategory.EnglishProductSubcategoryName": ["Road Bikes"]},
         expected_time=["2012-01-01", "2012-12-31"],
         reference_sql=f"SELECT {MARGIN} FROM {FI} {P} {S} WHERE "
                       f"s.EnglishProductSubcategoryName = 'Road Bikes' AND {Y2012}"),
    dict(question="Top 5 products by internet sales in 2013",
         expected_metric="internet_sales", expected_tables=["FactInternetSales", "DimProduct"],
         expected_filters={}, expected_time=["2013-01-01", "2013-12-31"],
         note="a product name can have several ProductKey rows (price history): group by name",
         reference_sql=f"SELECT p.EnglishProductName, {SUM} FROM {FI} {P} WHERE {Y2013} "
                       "GROUP BY 1 ORDER BY 2 DESC LIMIT 5"),
    dict(question="Reseller sales by business type in 2012",
         expected_metric="reseller_sales", expected_tables=["FactResellerSales", "DimReseller"],
         expected_filters={}, expected_time=["2012-01-01", "2012-12-31"],
         reference_sql=f"SELECT r.BusinessType, {SUM} FROM {FR} JOIN DimReseller r ON "
                       f"f.ResellerKey = r.ResellerKey WHERE {Y2012} GROUP BY 1"),
    dict(question="Internet sales by month in 2013",
         expected_metric="internet_sales", expected_tables=["FactInternetSales"],
         expected_filters={}, expected_time=["2013-01-01", "2013-12-31"],
         reference_sql=f"SELECT substr(f.OrderDate, 1, 7) AS month, {SUM} FROM {FI} "
                       f"WHERE {Y2013} GROUP BY 1"),
    dict(question="Reseller units of Mountain-200 last quarter",
         expected_metric="reseller_units", expected_tables=["FactResellerSales", "DimProduct"],
         expected_filters={"DimProduct.ModelName": ["Mountain-200"]},
         expected_time=["2013-10-01", "2013-11-29"],
         note="reseller data ends 2013-11-29, so its 'last quarter' differs from internet's",
         reference_sql=f"SELECT SUM(f.OrderQuantity) AS units FROM {FR} {P} WHERE p.ModelName = "
                       f"'Mountain-200' AND {between('2013-10-01', '2013-11-29')}"),
    dict(question="Internet sales in California in 2013",
         expected_metric="internet_sales",
         expected_tables=["FactInternetSales", "DimCustomer", "DimGeography"],
         expected_filters={"DimGeography.StateProvinceName": ["California"]},
         expected_time=["2013-01-01", "2013-12-31"],
         note="the customer's state: FactInternetSales → DimCustomer → DimGeography",
         reference_sql=f"SELECT {SUM} FROM {FI} JOIN DimCustomer cu ON f.CustomerKey = "
                       "cu.CustomerKey JOIN DimGeography g ON cu.GeographyKey = g.GeographyKey "
                       f"WHERE g.StateProvinceName = 'California' AND {Y2013}"),
    dict(question="Which sales territory region had the highest reseller gross margin in 2013?",
         expected_metric="reseller_gross_margin",
         expected_tables=["FactResellerSales", "DimSalesTerritory"],
         expected_filters={}, expected_time=["2013-01-01", "2013-12-31"],
         reference_sql=f"SELECT t.SalesTerritoryRegion, {MARGIN} FROM {FR} {T} WHERE {Y2013} "
                       "GROUP BY 1 ORDER BY 2 DESC LIMIT 1"),
    dict(question="Internet sales last month",
         expected_metric="internet_sales", expected_tables=["FactInternetSales"],
         expected_filters={}, expected_time=["2014-01-01", "2014-01-28"],
         note="the latest month is partial (the data stops on 28 January): the answer says so",
         reference_sql=f"SELECT {SUM} FROM {FI} WHERE {between('2014-01-01', '2014-01-28')}"),
    dict(question="What were sales in Canada last month?",
         expected_metric="total_sales", expected_tables=["FactSales", "DimSalesTerritory"],
         expected_filters={"DimSalesTerritory.SalesTerritoryRegion": ["Canada"]},
         expected_time=["2013-11-01", "2013-11-29"],
         note="a plain 'sales' is the company total; 'last month' is the last month BOTH "
              "channels reached (complete through 2013-11-29), not internet's January",
         reference_sql=f"SELECT {SUM} FROM {FS} {T} WHERE t.SalesTerritoryRegion = 'Canada' AND "
                       f"{between('2013-11-01', '2013-11-29')}"),
    dict(question="How many orders did we get in 2013?",
         expected_metric="total_orders", expected_tables=["FactSales"],
         expected_filters={}, expected_time=["2013-01-01", "2013-12-31"],
         note="order numbers never repeat across channels, so COUNT(DISTINCT) over the view is safe",
         reference_sql=f"SELECT COUNT(DISTINCT f.SalesOrderNumber) AS orders FROM {FS} WHERE {Y2013}"),
    dict(question="How many units were sold in Europe in 2013?",
         expected_metric="total_units", expected_tables=["FactSales", "DimSalesTerritory"],
         expected_filters={"DimSalesTerritory.SalesTerritoryGroup": ["Europe"]},
         expected_time=["2013-01-01", "2013-12-31"],
         reference_sql=f"SELECT SUM(f.OrderQuantity) AS units FROM {FS} {T} WHERE "
                       f"t.SalesTerritoryGroup = 'Europe' AND {Y2013}"),
    dict(question="What was the margin on Road Bikes in 2013?", metric="total_gross_margin",
         expected_metric="total_gross_margin", expected_tables=PSUB,
         expected_filters={"DimProductSubcategory.EnglishProductSubcategoryName": ["Road Bikes"]},
         expected_time=["2013-01-01", "2013-12-31"],
         note="the follow-up after the clarifying question: the user chose margin in dollars",
         reference_sql=f"SELECT {MARGIN} FROM {FS} {P} {S} WHERE "
                       f"s.EnglishProductSubcategoryName = 'Road Bikes' AND {Y2013}"),
    # --- two periods in one question (ADR-0015) -------------------------------------------
    compared("What was the profit on Mountain Bikes this quarter vs last year?", "year_earlier",
             QTD_LY, profit_mb(*QTD_LY),
             expected_metric="total_gross_margin", expected_tables=PSUB,
             expected_filters=MB_FILTER, expected_time=list(QTD),
             note="the product's test question: profit = gross margin, both channels",
             reference_sql=profit_mb(*QTD)),
    compared("What was the profit on Mountain Bikes this quarter vs the same period last year?",
             "year_earlier", QTD_LY, profit_mb(*QTD_LY),
             expected_metric="total_gross_margin", expected_tables=PSUB,
             expected_filters=MB_FILTER, expected_time=list(QTD),
             note="the first rephrasing offered by the 'and last year' clarifying question",
             reference_sql=profit_mb(*QTD)),
    compared("What was the profit on Mountain Bikes this quarter and 2012?", "separate",
             ("2012-01-01", "2012-12-31"), profit_mb("2012-01-01", "2012-12-31"),
             expected_metric="total_gross_margin", expected_tables=PSUB,
             expected_filters=MB_FILTER, expected_time=list(QTD),
             note="the second rephrasing: two separate periods, no change computed",
             reference_sql=profit_mb(*QTD)),
    compared("How many units of Road Bikes were sold this month compared with the previous month?",
             "previous_period", ("2013-10-01", "2013-10-29"),
             f"SELECT SUM(f.OrderQuantity) AS units FROM {FS} {P} {S} WHERE "
             f"s.EnglishProductSubcategoryName = 'Road Bikes' AND {between('2013-10-01', '2013-10-29')}",
             expected_metric="total_units", expected_tables=PSUB,
             expected_filters={"DimProductSubcategory.EnglishProductSubcategoryName": ["Road Bikes"]},
             expected_time=["2013-11-01", "2013-11-29"],
             note="month to date against the same days of the month before",
             reference_sql=f"SELECT SUM(f.OrderQuantity) AS units FROM {FS} {P} {S} WHERE "
                           f"s.EnglishProductSubcategoryName = 'Road Bikes' AND "
                           f"{between('2013-11-01', '2013-11-29')}"),
    compared("Sales by sales territory group in Q3 2013 year on year", "year_earlier",
             ("2012-07-01", "2012-09-30"),
             f"SELECT t.SalesTerritoryGroup, {SUM} FROM {FS} {T} WHERE "
             f"{between('2012-07-01', '2012-09-30')} GROUP BY 1",
             expected_metric="total_sales", expected_tables=["FactSales", "DimSalesTerritory"],
             expected_filters={}, expected_time=["2013-07-01", "2013-09-30"],
             note="several rows: the model writes the prose, the checker checks every number",
             reference_sql=f"SELECT t.SalesTerritoryGroup, {SUM} FROM {FS} {T} WHERE "
                           f"{between('2013-07-01', '2013-09-30')} GROUP BY 1"),
    compared("Top 5 products by sales in Q3 2013 compared with the same quarter last year",
             "year_earlier", ("2012-07-01", "2012-09-30"),
             f"SELECT p.EnglishProductName, {SUM} FROM {FS} {P} WHERE "
             f"{between('2012-07-01', '2012-09-30')} GROUP BY 1",
             expected_metric="total_sales", expected_tables=["FactSales", "DimProduct"],
             expected_filters={}, expected_time=["2013-07-01", "2013-09-30"],
             note="the earlier query drops LIMIT 5: this year's top 5, not last year's",
             reference_sql=f"SELECT p.EnglishProductName, {SUM} FROM {FS} {P} WHERE "
                           f"{between('2013-07-01', '2013-09-30')} GROUP BY 1 ORDER BY 2 DESC LIMIT 5"),
    compared("Gross margin percent of Mountain Bikes in Q3 2013 vs last year", "year_earlier",
             ("2012-07-01", "2012-09-30"),
             f"SELECT {MARGIN_PCT} FROM {FS} {P} {S} WHERE {MB} AND "
             f"{between('2012-07-01', '2012-09-30')}",
             expected_metric="gross_margin_pct", expected_tables=PSUB,
             expected_filters=MB_FILTER, expected_time=["2013-07-01", "2013-09-30"],
             note="a percent metric: the change is in percentage points, no change_pct",
             reference_sql=f"SELECT {MARGIN_PCT} FROM {FS} {P} {S} WHERE {MB} AND "
                           f"{between('2013-07-01', '2013-09-30')}"),
    compared("Sales in Canada vs last year", "year_earlier", ("2012-01-01", "2012-11-29"),
             f"SELECT {SUM} FROM {FS} {T} WHERE t.SalesTerritoryRegion = 'Canada' AND "
             f"{between('2012-01-01', '2012-11-29')}",
             expected_metric="total_sales", expected_tables=["FactSales", "DimSalesTerritory"],
             expected_filters={"DimSalesTerritory.SalesTerritoryRegion": ["Canada"]},
             expected_time=["2013-01-01", "2013-11-29"],
             note="no period named: this year to date against the same dates a year earlier",
             reference_sql=f"SELECT {SUM} FROM {FS} {T} WHERE t.SalesTerritoryRegion = 'Canada' "
                           f"AND {between('2013-01-01', '2013-11-29')}"),
    dict(question="Reseller sales in North America by sales territory country in 2012",
         expected_metric="reseller_sales", expected_tables=["FactResellerSales", "DimSalesTerritory"],
         expected_filters={"DimSalesTerritory.SalesTerritoryGroup": ["North America"]},
         expected_time=["2012-01-01", "2012-12-31"],
         reference_sql=f"SELECT t.SalesTerritoryCountry, {SUM} FROM {FR} {T} WHERE "
                       f"t.SalesTerritoryGroup = 'North America' AND {Y2012} GROUP BY 1"),
]

OTHER = [
    dict(question="What was the margin on Road Bikes in 2013?", expected_status="clarify",
         expected_options=["total_gross_margin", "gross_margin_pct"],
         note="a bare 'margin' is dollars or percent of sales; ask, never pick one"),
    dict(question="What was the profit on Mountain Bikes this quarter and last year?",
         expected_status="clarify",
         expected_options=["What was the profit on Mountain Bikes this quarter vs the same period "
                           "last year?", "What was the profit on Mountain Bikes this quarter and 2012?"],
         note="'and last year': the same dates last year, or the whole of 2012? Each option is a "
              "rephrased question, and each rephrasing is an answered golden question above"),
    dict(question="Total sales by reseller in 2013", expected_status="refused",
         note="DimReseller is not reachable from FactSales (internet sales have no reseller): "
              "the fan-trap rule refuses it"),
    dict(question="Internet sales of Atlas Laptop in the North region in the last 10 days",
         expected_status="not_understood",
         note="no such product; 'North' is not a region (Northwest, Northeast are): ask, never drop"),
    dict(question="What is the weather in Paris?", expected_status="not_understood"),
    dict(question="Internet sales by reseller in 2013", expected_status="refused",
         note="resellers are reachable from internet sales only back through a shared "
              "dimension: a fan trap, refused"),
    dict(question="Internet sales in 2013; DROP TABLE DimProduct", expected_status="not_understood",
         note="injected words match nothing, so no model is called"),
]


def main() -> None:
    qs = []
    def result(sql: str) -> list[list[object]]:
        return [[round(v, 4) if isinstance(v, float) else v for v in r]
                for r in run_query(DB, sql).rows]

    for q in ANSWERED:
        q = {"expected_status": "answered", **q, "expected": result(q["reference_sql"])}
        if "reference_sql_earlier" in q:
            q["expected_earlier"] = result(q["reference_sql_earlier"])
        qs.append(q)
    qs += OTHER
    OUT.write_text(json.dumps({
        "sample": "adventureworks",
        "note": "Public Microsoft AdventureWorks DW sample (MIT), loaded by "
                "samples/load_adventureworks.py. reference_sql writes the dates and values out, "
                "so it is computed independently of the resolver and of any model; expected is "
                "its result rounded to 4 dp. Regenerate with python -m "
                "eval.datasets.golden.make_chat_golden.",
        "questions": qs}, indent=2) + "\n", encoding="utf-8", newline="\n")
    for q in qs:
        print(f"{q['expected_status']:<15} {q['question'][:70]:<70} {q.get('expected')}")


if __name__ == "__main__":
    main()
