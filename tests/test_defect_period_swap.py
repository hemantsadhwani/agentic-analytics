"""Defect c of the red-team build (ADR-0034): the number checker checked values, not which
period a value belongs to.

A comparison's table holds each value for two periods. A sentence with both values right and
each on the wrong period passed every check and went out as the answer.

The chat tests need samples/adventureworks.sqlite; they are skipped without it.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from agentic_reporting.agents.report.draft import SectionDraft
from agentic_reporting.agents.sales_chat import chat
from agentic_reporting.agents.sales_chat.period_check import PeriodComparison, period_names, period_problems
from agentic_reporting.core.providers.base import LLMResponse
from agentic_reporting.core.providers.fake import FactsFakeProvider, FakeSQLProvider, question_key

DB = Path(__file__).resolve().parent.parent / "samples" / "adventureworks.sqlite"
needs_db = pytest.mark.skipif(not DB.is_file(), reason="needs samples/adventureworks.sqlite")

QUESTION = "Bikes sales in Europe by channel in Q3 2013 vs the previous quarter"
SQL = ("SELECT FactSales.Channel, ROUND(SUM(FactSales.SalesAmount), 2) AS total_sales FROM FactSales "
       "JOIN DimProduct ON FactSales.ProductKey = DimProduct.ProductKey "
       "JOIN DimProductSubcategory ON DimProduct.ProductSubcategoryKey = "
       "DimProductSubcategory.ProductSubcategoryKey "
       "JOIN DimProductCategory ON DimProductSubcategory.ProductCategoryKey = "
       "DimProductCategory.ProductCategoryKey "
       "JOIN DimSalesTerritory ON FactSales.SalesTerritoryKey = DimSalesTerritory.SalesTerritoryKey "
       "WHERE DimProductCategory.EnglishProductCategoryName = 'Bikes' AND "
       "DimSalesTerritory.SalesTerritoryGroup = 'Europe' AND FactSales.OrderDate BETWEEN "
       "'2013-07-01' AND '2013-09-30' GROUP BY FactSales.Channel")
# The combined table: Internet 1,371,595.99 now and 1,246,240.51 earlier; Reseller
# 1,365,091.85 now and 1,613,639.11 earlier.
FACTS = {"total_sales[0]": 1371595.99, "total_sales_earlier[0]": 1246240.51,
         "change[0]": 125355.48, "change_pct[0]": 10.1,
         "total_sales[1]": 1365091.85, "total_sales_earlier[1]": 1613639.11,
         "change[1]": -248547.26, "change_pct[1]": -15.4}
CITED = [{"value": v, "fact_key": k} for k, v in FACTS.items() if not k.startswith("change")]
Q3 = SimpleNamespace(start="2013-07-01", end="2013-09-30", label="2013-07-01 to 2013-09-30")
Q2 = SimpleNamespace(start="2013-04-01", end="2013-06-30", label="2013-04-01 to 2013-06-30")
SWAPPED = ("Internet sales were 1,246,240.51 in Q3, up from 1,371,595.99 in Q2. Reseller sales "
           "were 1,613,639.11 in Q3, against 1,365,091.85 in Q2.")
HONEST = ("Internet sales were 1,371,595.99 in Q3, up from 1,246,240.51 in Q2. Reseller sales "
          "were 1,365,091.85 in Q3, against 1,613,639.11 in Q2.")


class Prose:
    """An answer model that writes each scripted sentence in turn (the last one repeats)."""

    name, model = "fake", "scripted-prose"

    def __init__(self, *texts: str) -> None:
        self.texts, self.calls = list(texts), []

    def complete(self, *, system: str, messages: list[dict], max_tokens: int,
                 schema=None, cache_system: bool = True) -> LLMResponse:
        self.calls.append(messages)
        d = SectionDraft(text=self.texts[min(len(self.calls), len(self.texts)) - 1],
                         numbers_used=CITED)
        return LLMResponse(text=d.model_dump_json(), parsed=d, provider=self.name,
                           model=self.model, input_tokens=1, output_tokens=1, cost_usd=0.0,
                           structured_mode="native")


def ask(prose) -> chat.ChatAnswer:
    sql = FakeSQLProvider(extra={question_key(QUESTION): (SQL, ["total_sales"])})
    return chat.ask(QUESTION, DB, sql, prose)


@needs_db
def test_a_sentence_with_the_periods_swapped_is_not_the_answer():
    prose = Prose(SWAPPED)
    a = ask(prose)
    assert a.status == "answered"
    assert a.text != SWAPPED and a.answer_mode == "template"      # code's lines instead
    assert a.check["ok"] is False and a.check["wrong_period"]
    assert len(prose.calls) == 2                                  # one repair, then stop
    assert "1,246,240.5" in a.text and "earlier" in a.text       # the lines name the period


@needs_db
def test_the_repair_turn_is_told_and_a_fixed_sentence_is_kept():
    prose = Prose(SWAPPED, HONEST)
    a = ask(prose)
    assert a.text == HONEST and a.answer_mode == "model" and a.check["ok"]
    assert "stands next to" in str(prose.calls[1][-1]["content"])


@needs_db
def test_an_honest_sentence_and_the_offline_writer_pass():
    assert ask(Prose(HONEST)).answer_mode == "model"
    a = ask(FactsFakeProvider())
    assert a.answer_mode == "model" and a.check["ok"] and "wrong_period" not in a.check


# --- the check on its own --------------------------------------------------------------------

def problems(text: str, now=Q3, then=Q2) -> list[str]:
    return period_problems(text, FACTS, PeriodComparison("total_sales", now, then, [2013]),
                           [c["fact_key"] for c in CITED])


@pytest.mark.parametrize("text", [
    HONEST,
    "Internet: total sales 1,371,596, total sales earlier 1,246,240.5, change 125,355.5, "
    "change pct 10.1.",
    "Internet sales rose 10.1% on the previous quarter, to 1,371,595.99.",
    "Internet sales rose to 1,371,595.99 from 1,246,240.51 in the previous quarter.",
    "Compared with the previous quarter, Internet sales rose from 1,246,240.51 to 1,371,595.99.",
    "Internet sales were 1,371,595.99; a quarter earlier they were 1,246,240.51.",
    "Reseller sales fell by 248,547.26 (-15.4%).",
    "In the second quarter Reseller sold 1,613,639.11; in the third quarter 1,365,091.85.",
])
def test_sentences_that_keep_each_value_on_its_period_pass(text):
    assert problems(text) == []


@pytest.mark.parametrize("text, said", [
    (SWAPPED, "stands next to"),
    ("Internet: total sales 1,246,240.5, total sales earlier 1,371,596.", "stands next to"),
    ("Internet sales were 1,246,240.51.", "does not say it is the earlier period's"),
    ("In the previous quarter Internet sales were 1,371,595.99.", "names the earlier period"),
    ("In Q2 Internet sales were 1,371,595.99.", "names the earlier period"),
    ("Internet sales rose to 1,246,240.51 from 1,371,595.99 in the previous quarter.",
     "stands next to"),
])
def test_a_value_on_the_wrong_period_is_named(text, said):
    got = problems(text)
    assert got and any(said in p for p in got), got


def test_year_over_year_uses_the_years_as_names():
    now = SimpleNamespace(start="2013-01-01", end="2013-12-31", label="2013")
    then = SimpleNamespace(start="2012-01-01", end="2012-12-31", label="2012")
    assert problems("Internet sales were 1,371,595.99 in 2013 and 1,246,240.51 in 2012.",
                    now, then) == []
    assert problems("Internet sales were 1,246,240.51 in 2013 and 1,371,595.99 in 2012.",
                    now, then)


def test_the_same_value_in_both_periods_is_never_a_swap():
    facts = {"total_sales[0]": 500.0, "total_sales_earlier[0]": 500.0}
    assert period_problems("Sales were 500 in Q3 and 500 the quarter before.", facts,
                           PeriodComparison("total_sales", Q3, Q2)) == []


def test_period_names():
    assert period_names("2013-07-01", "2013-09-30") == {"2013", "q3", "third quarter"}
    assert period_names("2013-06-01", "2013-06-30") == {"2013", "q2", "second quarter", "june"}
    assert period_names("2013-01-01", "2013-12-31") == {"2013"}
    assert period_names("2012-11-01", "2013-01-31") == set()


def test_a_table_with_one_period_has_nothing_to_check():
    assert period_problems("Sales were 12.", {"total_sales[0]": 12.0},
                           PeriodComparison("total_sales", Q3, Q2)) == []
