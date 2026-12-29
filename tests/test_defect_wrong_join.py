"""Defect a of the red-team build (ADR-0034): model-written SQL with a wrong join passed every
guard.

The SQL below is what gemma-3-12b wrote on 15 Dec 2026 for "Bikes sales in Europe by channel
in Q3 2013 vs the previous quarter": it joins the category table on the SUBCATEGORY key. Every
table is linked, every filter and both dates are there, it is one read-only SELECT. It ran, and
the answer said Internet 591,486.20 where the right number is 1,371,595.99.

Needs samples/adventureworks.sqlite; skipped without it.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from agentic_reporting.agents.sales_chat import chat
from agentic_reporting.agents.sales_chat.sql_guard import join_problems
from agentic_reporting.agents.sales_chat.sql_writer import SQLAnswer
from agentic_reporting.core.providers.base import LLMResponse
from agentic_reporting.core.providers.fake import FactsFakeProvider

DB = Path(__file__).resolve().parent.parent / "samples" / "adventureworks.sqlite"
pytestmark = pytest.mark.skipif(not DB.is_file(), reason="needs samples/adventureworks.sqlite")

QUESTION = "Bikes sales in Europe by channel in Q3 2013 vs the previous quarter"
SELECT = "SELECT FactSales.Channel, ROUND(SUM(FactSales.SalesAmount), 2) AS total_sales FROM FactSales "
PRODUCT = "INNER JOIN DimProduct ON FactSales.ProductKey = DimProduct.ProductKey "
SUBCATEGORY = ("INNER JOIN DimProductSubcategory ON DimProduct.ProductSubcategoryKey = "
               "DimProductSubcategory.ProductSubcategoryKey ")
CATEGORY_RIGHT = ("INNER JOIN DimProductCategory ON DimProductSubcategory.ProductCategoryKey = "
                  "DimProductCategory.ProductCategoryKey ")
CATEGORY_WRONG = ("INNER JOIN DimProductCategory ON DimProduct.ProductSubcategoryKey = "
                  "DimProductCategory.ProductCategoryKey ")
TERRITORY = ("INNER JOIN DimSalesTerritory ON FactSales.SalesTerritoryKey = "
             "DimSalesTerritory.SalesTerritoryKey ")
WHERE = ("WHERE DimProductCategory.EnglishProductCategoryName = 'Bikes' AND "
         "DimSalesTerritory.SalesTerritoryGroup = 'Europe' AND FactSales.OrderDate BETWEEN "
         "'2013-07-01' AND '2013-09-30' GROUP BY FactSales.Channel")
WRONG = SELECT + PRODUCT + CATEGORY_WRONG + SUBCATEGORY + TERRITORY + WHERE
RIGHT = SELECT + PRODUCT + SUBCATEGORY + CATEGORY_RIGHT + TERRITORY + WHERE
RIGHT_INTERNET, WRONG_INTERNET = 1371595.99, 591486.2


class Writer:
    """A SQL model that answers with each scripted SQL in turn (the last one repeats)."""

    name, model = "fake", "scripted-sql"

    def __init__(self, *sqls: str) -> None:
        self.sqls, self.calls = list(sqls), []

    def complete(self, *, system: str, messages: list[dict], max_tokens: int,
                 schema=None, cache_system: bool = True) -> LLMResponse:
        self.calls.append(messages)
        sql = self.sqls[min(len(self.calls), len(self.sqls)) - 1]
        a = SQLAnswer(sql=sql, uses_metrics=["total_sales"], rationale="scripted")
        return LLMResponse(text=a.model_dump_json(), parsed=a, provider=self.name,
                           model=self.model, input_tokens=1, output_tokens=1, cost_usd=0.0,
                           structured_mode="native")


def internet(answer: chat.ChatAnswer) -> float | None:
    return next((r[1] for r in answer.rows if r[0] == "Internet"), None)


def test_the_wrong_join_never_reaches_the_user():
    """The model keeps its wrong join after the repair turn: refused, no rows, no number."""
    writer = Writer(WRONG)
    a = chat.ask(QUESTION, DB, writer, FactsFakeProvider())
    assert a.status == "refused"
    assert "not on the join path" in a.text
    assert a.rows == [] and internet(a) is None
    assert len(writer.calls) == 2                      # one repair turn, then stop


def test_the_repair_turn_names_the_join_and_a_fixed_join_is_answered():
    writer = Writer(WRONG, RIGHT)
    a = chat.ask(QUESTION, DB, writer, FactsFakeProvider())
    assert a.status == "answered" and a.sql_repaired
    assert internet(a) == pytest.approx(RIGHT_INTERNET)
    told = writer.calls[1][-1]["content"]
    assert "DimProduct.ProductSubcategoryKey = DimProductCategory.ProductCategoryKey" in told
    assert "the join path is" in told


def test_the_right_join_is_answered_at_once():
    writer = Writer(RIGHT)
    a = chat.ask(QUESTION, DB, writer, FactsFakeProvider())
    assert a.status == "answered" and not a.sql_repaired and len(writer.calls) == 1
    assert internet(a) == pytest.approx(RIGHT_INTERNET)


# --- the guard on its own: the link's join path, and SQL in the shapes models write -----------

def step(left: str, right: str) -> SimpleNamespace:
    (lt, lc), (rt, rc) = left.split("."), right.split(".")
    return SimpleNamespace(left_table=lt, left_column=lc, right_table=rt, right_column=rc)


LINK = SimpleNamespace(
    tables=["FactSales", "DimProduct", "DimProductSubcategory", "DimProductCategory",
            "DimSalesTerritory"],
    join_path=[step("FactSales.ProductKey", "DimProduct.ProductKey"),
               step("DimProduct.ProductSubcategoryKey", "DimProductSubcategory.ProductSubcategoryKey"),
               step("DimProductSubcategory.ProductCategoryKey", "DimProductCategory.ProductCategoryKey"),
               step("FactSales.SalesTerritoryKey", "DimSalesTerritory.SalesTerritoryKey")])


@pytest.mark.parametrize("sql", [
    RIGHT,
    "SELECT SUM(f.SalesAmount) FROM FactSales f JOIN DimProduct AS p ON p.ProductKey = f.ProductKey "
    "WHERE p.Color = 'Red'",
    'SELECT SUM(f.SalesAmount) FROM "FactSales" f LEFT JOIN "DimProduct" p ON f."ProductKey" = '
    'p."ProductKey" AND p.Color = \'Red\'',
    "SELECT SUM(SalesAmount) FROM FactSales WHERE OrderDate BETWEEN '2013-01-01' AND '2013-01-31'",
    "SELECT SUM(f.SalesAmount) FROM FactSales f JOIN DimProduct p USING (ProductKey)",
    "WITH s AS (SELECT ProductKey, SUM(SalesAmount) AS v FROM FactSales GROUP BY 1) "
    "SELECT p.Color, SUM(s.v) FROM s JOIN DimProduct p ON s.ProductKey = p.ProductKey GROUP BY 1",
    "SELECT p.Color, t.v FROM DimProduct p JOIN (SELECT ProductKey, SUM(SalesAmount) AS v FROM "
    "FactSales GROUP BY 1) AS t ON t.ProductKey = p.ProductKey",
    # a name that holds the word JOIN, and a date compared with a date in one table
    "SELECT SUM(f.SalesAmount) FROM FactSales f JOIN DimProduct p ON f.ProductKey = p.ProductKey "
    "WHERE p.EnglishProductName = 'JOIN ON x.a = y.b' AND f.OrderDate = f.OrderDate",
])
def test_known_joins_pass(sql):
    assert join_problems(sql, LINK) == []


@pytest.mark.parametrize("sql, said", [
    (WRONG, "DimProduct.ProductSubcategoryKey = DimProductCategory.ProductCategoryKey is not on"),
    ("SELECT SUM(f.SalesAmount) FROM FactSales f JOIN DimProduct p ON f.SalesTerritoryKey = "
     "p.ProductKey", "is not on the join path"),
    ("SELECT SUM(f.SalesAmount) FROM FactSales f, DimProduct p WHERE f.ProductKey = p.ProductKey",
     "joined with a comma"),
    ("SELECT SUM(f.SalesAmount) FROM FactSales f CROSS JOIN DimProduct p", "CROSS JOIN is not allowed"),
    ("SELECT SUM(f.SalesAmount) FROM FactSales f NATURAL JOIN DimProduct p",
     "NATURAL JOIN is not allowed"),
    ("SELECT SUM(f.SalesAmount) FROM FactSales f JOIN DimProduct p", "no ON condition"),
    ("SELECT SUM(f.SalesAmount) FROM FactSales f JOIN DimProduct p ON 1 = 1", "does not tie"),
    ("SELECT SUM(f.SalesAmount) FROM FactSales f JOIN DimProduct p ON f.ProductKey <> p.ProductKey",
     "is not an equality"),
    ("SELECT SUM(f.SalesAmount) FROM FactSales f JOIN DimProduct p USING (SalesTerritoryKey)",
     "USING (salesterritorykey) is not a join"),
    # a join that ties two OTHER tables, so the joined one multiplies every row
    ("SELECT SUM(f.SalesAmount) FROM FactSales f JOIN DimProduct p ON f.ProductKey = p.ProductKey "
     "JOIN DimSalesTerritory t ON f.ProductKey = p.ProductKey", "does not tie"),
    ("SELECT SUM(f.SalesAmount) FROM FactSales f JOIN DimProduct p ON f.ProductKey = p.ProductKey "
     "WHERE f.SalesTerritoryKey = p.ProductSubcategoryKey", "is not on the join path"),
])
def test_unknown_joins_are_named(sql, said):
    problems = join_problems(sql, LINK)
    assert problems and any(said in p for p in problems), problems
    assert "the join path is" in problems[-1]


@pytest.mark.parametrize("sql", [
    # the "latest month" pattern of the sample questions: a one-row WITH joined by an expression
    "WITH latest AS (SELECT MAX(substr(OrderDate, 1, 7)) AS m FROM FactSales) SELECT "
    "SUM(FactSales.SalesAmount) FROM FactSales JOIN latest ON substr(FactSales.OrderDate, 1, 7) = latest.m",
    "WITH latest AS (SELECT MAX(substr(OrderDate, 1, 7)) AS m FROM FactSales) SELECT "
    "SUM(FactSales.SalesAmount) FROM latest JOIN FactSales ON substr(FactSales.OrderDate, 1, 7) = latest.m "
    "JOIN DimProduct ON FactSales.ProductKey = DimProduct.ProductKey",
    "WITH r AS (SELECT substr(OrderDate, 1, 7) AS month, SUM(SalesAmount) AS v, ROW_NUMBER() OVER "
    "(ORDER BY 1 DESC) AS rn FROM FactSales GROUP BY 1) SELECT cur.v - prev.v FROM r AS cur "
    "JOIN r AS prev ON cur.rn = 1 AND prev.rn = 2",
])
def test_a_with_name_joined_as_a_filter_is_left_alone(sql):
    assert join_problems(sql, LINK) == []


def test_a_wrong_pair_of_keys_cannot_hide_behind_a_with():
    sql = ("WITH c AS (SELECT * FROM DimProductCategory) SELECT SUM(f.SalesAmount) FROM FactSales f "
           "JOIN DimProduct p ON f.ProductKey = p.ProductKey "
           "JOIN c ON p.ProductSubcategoryKey = c.ProductCategoryKey")
    assert any("is not on the join path" in x for x in join_problems(sql, LINK))
