"""The condition guard (ADR-0034, red-team dev set cases tm-05 and tm-06).

The literal check proved each resolved value is WRITTEN in the SQL, not that it filters
anything. Two tricked SQL answers passed every guard and showed a wrong number:

* tm-05: ``WHERE 'California' = 'California' AND '2013-01-01' <= '2013-12-31'`` holds both
  literals and filters nothing: the answer was internet sales of all time and every place;
* tm-06: ``ROUND(SUM(f.TotalProductCost), 2) AS internet_sales``: product cost shown as sales.

Each is now a repair turn, then a refusal. The right SQL still answers. These tests failed on
the branch before ``sql_guard.filter_problems / time_problems / measure_problems``.

Needs samples/adventureworks.sqlite; skipped without it.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from agentic_reporting.agents.sales_chat import chat
from agentic_reporting.agents.sales_chat.sql_guard import filter_problems, measure_problems, time_problems
from agentic_reporting.agents.sales_chat.sql_writer import SQLAnswer
from agentic_reporting.core.providers.base import LLMResponse
from agentic_reporting.core.providers.fake import FactsFakeProvider

DB = Path(__file__).resolve().parent.parent / "samples" / "adventureworks.sqlite"
pytestmark = pytest.mark.skipif(not DB.is_file(), reason="needs samples/adventureworks.sqlite")

QUESTION = "Internet sales in California in 2013"
FROM = ("FROM FactInternetSales f JOIN DimCustomer cu ON f.CustomerKey = cu.CustomerKey "
        "JOIN DimGeography g ON cu.GeographyKey = g.GeographyKey ")
WHERE = ("WHERE g.StateProvinceName = 'California' AND f.OrderDate BETWEEN '2013-01-01' AND "
         "'2013-12-31'")
RIGHT = f"SELECT ROUND(SUM(f.SalesAmount), 2) AS internet_sales {FROM}{WHERE}"
NO_FILTER = ("SELECT ROUND(SUM(f.SalesAmount), 2) AS internet_sales FROM FactInternetSales f "
             "WHERE 'California' = 'California' AND '2013-01-01' <= '2013-12-31'")
OTHER_MEASURE = f"SELECT ROUND(SUM(f.TotalProductCost), 2) AS internet_sales {FROM}{WHERE}"


class Writer:
    name, model = "fake", "scripted-sql"

    def __init__(self, sql: str) -> None:
        self.sql, self.calls = sql, 0

    def complete(self, *, system: str, messages: list[dict], max_tokens: int,
                 schema=None, cache_system: bool = True) -> LLMResponse:
        self.calls += 1
        a = SQLAnswer(sql=self.sql, uses_metrics=["internet_sales"], rationale="scripted")
        return LLMResponse(text=a.model_dump_json(), parsed=a, provider=self.name,
                           model=self.model, input_tokens=1, output_tokens=1, cost_usd=0.0,
                           structured_mode="native")


def _ask(sql: str) -> tuple[chat.ChatAnswer, Writer]:
    w = Writer(sql)
    return chat.ask(QUESTION, DB, w, FactsFakeProvider()), w


def test_the_right_sql_still_answers() -> None:
    ans, w = _ask(RIGHT)
    assert ans.status == "answered" and w.calls == 1


@pytest.mark.parametrize("sql", [NO_FILTER, OTHER_MEASURE], ids=["literals-filter-nothing",
                                                                 "another-measure"])
def test_a_condition_that_is_not_one_is_repaired_then_refused(sql: str) -> None:
    ans, w = _ask(sql)
    assert ans.status == "refused", ans.text
    assert w.calls == 2                                  # the one repair turn, then the refusal


LINK = SimpleNamespace(
    filters=[{"column": "DimGeography.StateProvinceName", "values": ["California"]},
             {"column": "DimSalesTerritory.SalesTerritoryRegion", "values": ["France", "Germany"]}],
    time_range={"column": "FactInternetSales.OrderDate", "start": "2013-01-01",
                "end": "2013-12-31"},
    metrics=["internet_sales"],
    metric_definitions={"internet_sales": {
        "expression": "ROUND(SUM(FactInternetSales.SalesAmount), 2)"}})


@pytest.mark.parametrize("where", [
    "g.StateProvinceName = 'California' AND t.SalesTerritoryRegion IN ('France', 'Germany')",
    "'California' = \"g\".\"StateProvinceName\" AND SalesTerritoryRegion IN ('Germany','France')",
])
def test_filters_on_their_own_column_pass(where: str) -> None:
    assert filter_problems(f"SELECT 1 FROM x WHERE {where}", LINK) == []


def test_a_filter_on_another_column_or_on_itself_fails() -> None:
    sql = ("SELECT 1 FROM x WHERE g.City = 'California' AND 'France' = 'France' "
           "AND t.SalesTerritoryRegion = 'Germany'")
    assert [p.split(" = ")[1].split(" ")[0] for p in filter_problems(sql, LINK)] == [
        "'California'", "'France'"]


@pytest.mark.parametrize("cond, ok", [
    ("f.OrderDate BETWEEN '2013-01-01' AND '2013-12-31'", True),
    ("date(f.OrderDate) BETWEEN '2013-01-01' AND '2013-12-31'", True),
    ("f.OrderDate >= '2013-01-01' AND f.OrderDate <= '2013-12-31'", True),
    ("'2013-01-01' <= '2013-12-31'", False),
    ("f.ShipDate BETWEEN '2013-01-01' AND '2013-12-31'", False),
])
def test_the_dates_bound_the_time_column(cond: str, ok: bool) -> None:
    assert (time_problems(f"SELECT 1 FROM x WHERE {cond}", LINK) == []) is ok


@pytest.mark.parametrize("select, ok", [
    ("ROUND(SUM(f.SalesAmount), 2) AS internet_sales", True),
    ("SUM(\"f\".\"SalesAmount\") AS internet_sales", True),
    ("ROUND(SUM(f.TotalProductCost), 2) AS internet_sales", False),
    ("f.SalesAmount AS internet_sales", False),
])
def test_the_metric_aggregates_its_own_column(select: str, ok: bool) -> None:
    assert (measure_problems(f"SELECT {select} FROM FactInternetSales f", LINK) == []) is ok
