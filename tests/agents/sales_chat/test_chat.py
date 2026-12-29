"""The chatbot path on a tiny AdventureWorks-shaped database (offline, no download).

The tiny database has the ``FactSales`` view too, so company totals work here; the ontology
spine's own tests (views, totals, complete-through, two periods) are in ``test_spine.py``.

Covers: the time resolver, the value index, the linker's star-schema rules (CamelCase, *Key,
one-way joins, ambiguity), the chat pipeline's ask-back / refuse / repair behaviour, the
checker's name masking, and the hash-chained audit log.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from agentic_reporting.agents.sales_chat.chat import AskOptions, ask, template_answer
from agentic_reporting.agents.sales_chat.sql_writer import SQLAnswer
from agentic_reporting.agents.sales_chat.timeframe import resolve
from agentic_reporting.core.check import RowText, check_section
from agentic_reporting.core.providers.base import LLMResponse
from agentic_reporting.core.providers.fake import FactsFakeProvider
from agentic_reporting.data.schema_graph import build_schema_graph, is_key, link, tokens
from agentic_reporting.data.values import add_to_graph, build_value_index

SCHEMA = """
CREATE TABLE DimSalesTerritory (SalesTerritoryKey INTEGER PRIMARY KEY, SalesTerritoryRegion TEXT,
  SalesTerritoryCountry TEXT, SalesTerritoryGroup TEXT);
CREATE TABLE DimProduct (ProductKey INTEGER PRIMARY KEY, EnglishProductName TEXT, ModelName TEXT,
  Color TEXT);
CREATE TABLE DimGeography (GeographyKey INTEGER PRIMARY KEY, StateProvinceName TEXT,
  SalesTerritoryKey INTEGER REFERENCES DimSalesTerritory(SalesTerritoryKey));
CREATE TABLE DimCustomer (CustomerKey INTEGER PRIMARY KEY,
  GeographyKey INTEGER REFERENCES DimGeography(GeographyKey));
CREATE TABLE DimReseller (ResellerKey INTEGER PRIMARY KEY, ResellerName TEXT, BusinessType TEXT,
  GeographyKey INTEGER REFERENCES DimGeography(GeographyKey));
CREATE TABLE FactInternetSales (ProductKey INTEGER REFERENCES DimProduct(ProductKey),
  CustomerKey INTEGER REFERENCES DimCustomer(CustomerKey),
  SalesTerritoryKey INTEGER REFERENCES DimSalesTerritory(SalesTerritoryKey),
  SalesOrderNumber TEXT, OrderQuantity INTEGER, SalesAmount REAL, TotalProductCost REAL,
  OrderDate TEXT);
CREATE TABLE FactResellerSales (ProductKey INTEGER REFERENCES DimProduct(ProductKey),
  ResellerKey INTEGER REFERENCES DimReseller(ResellerKey),
  SalesTerritoryKey INTEGER REFERENCES DimSalesTerritory(SalesTerritoryKey),
  SalesOrderNumber TEXT, OrderQuantity INTEGER, SalesAmount REAL, TotalProductCost REAL,
  OrderDate TEXT);
INSERT INTO DimSalesTerritory VALUES (1,'Northwest','United States','North America'),
  (2,'Canada','Canada','North America'), (3,'France','France','Europe');
INSERT INTO DimProduct VALUES (1,'Mountain-200 Black, 38','Mountain-200','Black'),
  (2,'Road-150 Red, 44','Road-150','Red');
INSERT INTO DimGeography VALUES (1,'Washington',1),(2,'Ontario',2);
INSERT INTO DimCustomer VALUES (1,1),(2,2);
INSERT INTO DimReseller VALUES (1,'Bike World','Warehouse',1);
INSERT INTO FactInternetSales VALUES (1,1,1,'SO1',1,100.0,60.0,'2014-01-20'),
  (1,1,1,'SO2',2,200.0,120.0,'2014-01-28'), (2,2,2,'SO3',1,50.0,30.0,'2014-01-10'),
  (2,2,3,'SO4',1,70.0,40.0,'2013-12-15');
INSERT INTO FactResellerSales VALUES (1,1,1,'SO9',5,500.0,450.0,'2013-11-29');
CREATE VIEW FactSales AS
  SELECT 'Internet' AS Channel, ProductKey, SalesTerritoryKey, SalesOrderNumber, OrderQuantity,
         SalesAmount, TotalProductCost, OrderDate FROM FactInternetSales
  UNION ALL
  SELECT 'Reseller' AS Channel, ProductKey, SalesTerritoryKey, SalesOrderNumber, OrderQuantity,
         SalesAmount, TotalProductCost, OrderDate FROM FactResellerSales;
"""


@pytest.fixture
def aw(tmp_path: Path) -> Path:
    db = tmp_path / "aw.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()
    return db


class Scripted:
    """Answers the SQL prompt with the given SQL, one per call; records every call."""

    name, model = "fake", "scripted-sql-1"

    def __init__(self, *sqls: str, metric: str = "internet_sales") -> None:
        self.sqls, self.metric, self.calls = list(sqls), metric, []

    def complete(self, **kw: Any) -> LLMResponse:
        self.calls.append(kw)
        sql = self.sqls.pop(0) if len(self.sqls) > 1 else self.sqls[0]
        a = SQLAnswer(sql=sql, uses_metrics=[self.metric], rationale="test")
        return LLMResponse(text=a.model_dump_json(), parsed=a, provider=self.name,
                           model=self.model, input_tokens=10, output_tokens=5, cost_usd=0.0,
                           structured_mode="native")


NW_10 = ("SELECT ROUND(SUM(FactInternetSales.SalesAmount), 2) AS internet_sales "
         "FROM FactInternetSales JOIN DimProduct ON FactInternetSales.ProductKey = "
         "DimProduct.ProductKey JOIN DimSalesTerritory ON FactInternetSales.SalesTerritoryKey = "
         "DimSalesTerritory.SalesTerritoryKey WHERE DimProduct.EnglishProductName = "
         "'Mountain-200 Black, 38' AND DimSalesTerritory.SalesTerritoryRegion = 'Northwest' "
         "AND FactInternetSales.OrderDate BETWEEN '2014-01-19' AND '2014-01-28'")
Q_NW = "What were internet sales of Mountain-200 Black, 38 in the Northwest in the last 10 days?"


# --- time ---------------------------------------------------------------------------------

@pytest.mark.parametrize("q, start, end", [
    ("sales in the last 10 days", "2014-01-19", "2014-01-28"),
    ("past two weeks", "2014-01-15", "2014-01-28"),
    ("last 3 months", "2013-11-01", "2014-01-28"),
    ("last month", "2014-01-01", "2014-01-28"),
    ("previous month", "2013-12-01", "2013-12-31"),
    ("last quarter", "2014-01-01", "2014-01-28"),
    ("prior quarter", "2013-10-01", "2013-12-31"),
    ("this year", "2014-01-01", "2014-01-28"),
    ("previous year", "2013-01-01", "2013-12-31"),
    ("in Q3 2013", "2013-07-01", "2013-09-30"),
    ("2012 q4", "2012-10-01", "2012-12-31"),
    ("in February 2012", "2012-02-01", "2012-02-29"),
    ("in 2012 and 2013", "2012-01-01", "2013-12-31"),
    ("yesterday", "2014-01-27", "2014-01-27"),
])
def test_time_words_resolve_against_the_data_not_today(q: str, start: str, end: str) -> None:
    tr = resolve(q, date(2014, 1, 28))
    assert tr is not None and (tr.start, tr.end) == (start, end)


def test_no_time_words_resolve_to_nothing() -> None:
    assert resolve("internet sales by region", date(2014, 1, 28)) is None


# --- linker on a star schema --------------------------------------------------------------

def test_camelcase_and_key_columns() -> None:
    assert tokens("EnglishProductName") == ["english", "product", "name"]
    assert tokens("order_date") == ["order", "date"]
    assert is_key("ProductKey") and is_key("customer_id") and not is_key("SalesAmount")


def test_joins_go_from_fact_to_dimension_only(aw: Path) -> None:
    g = build_schema_graph(aw)
    lr = link("internet sales by reseller", g)
    assert "DimReseller" in lr.unreachable            # fan trap: refused, not joined
    lr = link("internet sales by sales territory group", g)
    assert lr.tables == ["FactInternetSales", "DimSalesTerritory"] and not lr.unreachable


def test_a_word_with_two_governed_meanings_asks(aw: Path) -> None:
    g = build_schema_graph(aw)
    lr = link("margin last month", g)
    assert lr.clarify and {o["metric"] for o in lr.clarify["options"]} == {
        "total_gross_margin", "gross_margin_pct"}
    assert not link("gross margin last month", g).clarify
    # "%" is "percent": it used to be dropped, so this read as the dollar margin (10 Dec 2026)
    assert link("gross margin % by product category in 2013", g).metrics[0] == "gross_margin_pct"
    assert link("gross margin by product category in 2013", g).metrics[0] == "total_gross_margin"
    assert link("margin last month", g, metric="gross_margin_pct").metrics[0] == "gross_margin_pct"
    # a plain "sales" is the company total now (ADR-0014), not a question back
    assert link("sales last month", g).metrics[0] == "total_sales"
    assert link("sales last month", g, metric="reseller_sales").metrics[0] == "reseller_sales"


# --- value index --------------------------------------------------------------------------

def test_longest_value_wins_and_alternatives_are_kept(aw: Path) -> None:
    g = build_schema_graph(aw)
    idx = build_value_index(aw, g)
    found = {(m.column, m.value) for m in idx.match(Q_NW)}
    assert found == {("DimProduct.EnglishProductName", "Mountain-200 Black, 38"),
                     ("DimSalesTerritory.SalesTerritoryRegion", "Northwest")}
    found = {(m.column, m.value) for m in idx.match("mountain-200 black sales")}
    assert found == {("DimProduct.ModelName", "Mountain-200"), ("DimProduct.Color", "Black")}
    canada = idx.match("sales in canada")[0]
    assert canada.column == "DimSalesTerritory.SalesTerritoryRegion"
    assert canada.alternatives == ["sales territory country: DimSalesTerritory.SalesTerritoryCountry"]


def test_only_listed_columns_are_read(aw: Path) -> None:
    idx = build_value_index(aw, build_schema_graph(aw))
    assert "FactInternetSales.SalesOrderNumber" not in idx.values     # not an entity column
    assert not idx.match("order SO1")


def test_suggestions_and_hierarchy(aw: Path) -> None:
    g = build_schema_graph(aw)
    idx = build_value_index(aw, g)
    assert idx.suggest("north west")[0]["value"] == "Northwest"
    assert idx.suggest("atlas laptop") == []
    add_to_graph(g, idx)
    # "the North region": a place slot, so only places are offered (dev showed "Shorts", 10 Dec)
    assert all(s["column"].startswith(("DimSalesTerritory.", "DimGeography."))
               for s in idx.suggest("north", kind="Territory"))
    from agentic_reporting.agents.sales_chat.chat.words import _slot_kind
    assert _slot_kind("Internet sales in the North region in 2013", "North") == "Territory"
    assert _slot_kind("Sales of north bikes", "north") is None
    assert g.has_edge("value:DimGeography.StateProvinceName=Ontario",
                      "value:DimSalesTerritory.SalesTerritoryRegion=Canada")


# --- checker: digits inside a known name ---------------------------------------------------

def test_a_number_inside_a_data_name_is_not_a_claim() -> None:
    text = "Mountain-200 Black, 38 sold 300 in total."
    facts, used = {"s[0]": 300.0}, [{"value": 300.0, "fact_key": "s[0]"}]
    assert not check_section(text, facts, [], used).ok
    assert check_section(text, facts, [], used, RowText(names=["Mountain-200 Black, 38"])).ok
    assert not check_section("Mountain-200 Black, 38 sold 999.", facts, [], used,
                             RowText(names=["Mountain-200 Black, 38"])).ok


# --- the chat pipeline --------------------------------------------------------------------

def test_answered_with_filters_dates_and_a_template(aw: Path) -> None:
    p = Scripted(NW_10)
    a = ask(Q_NW, aw, p, FactsFakeProvider())
    assert a.status == "answered" and a.rows == [[300.0]]
    assert a.time_range["start"] == "2014-01-19" and a.data_as_of == "2014-01-28"
    assert a.answer_mode == "template" and "300" in a.text and len(p.calls) == 1
    assert any("partial month" in s for s in a.assumptions)


def test_clarify_then_answer(aw: Path) -> None:
    p = Scripted(NW_10)
    a = ask("What was the margin in the Northwest in 2013?", aw, p)
    assert a.status == "clarify" and not p.calls and {o["metric"] for o in a.options} == {
        "total_gross_margin", "gross_margin_pct"}
    sql = ("SELECT ROUND(SUM(FactSales.SalesAmount - FactSales.TotalProductCost), 2) AS "
           "total_gross_margin FROM FactSales JOIN DimSalesTerritory ON "
           "FactSales.SalesTerritoryKey = DimSalesTerritory.SalesTerritoryKey WHERE "
           "DimSalesTerritory.SalesTerritoryRegion = 'Northwest' AND FactSales.OrderDate "
           "BETWEEN '2013-01-01' AND '2013-12-31'")
    a = ask("What was the margin in the Northwest in 2013?", aw,
            Scripted(sql, metric="total_gross_margin"), options=AskOptions(metric="total_gross_margin"))
    assert a.status == "answered" and a.rows == [[50.0]]


def test_unknown_words_stop_the_run_before_any_model_call(aw: Path) -> None:
    for q in ("Internet sales of Atlas Laptop in the North region last 10 days",
              "Internet sales in 2013; DROP TABLE DimProduct"):
        p = Scripted("SELECT 1")
        a = ask(q, aw, p)
        assert a.status == "not_understood" and not p.calls
    a = ask("Internet sales in the North West last month", aw, Scripted("SELECT 1"))
    assert any(o["label"].startswith("Northwest") for o in a.options)


def test_fan_trap_is_refused(aw: Path) -> None:
    p = Scripted("SELECT 1")
    a = ask("Internet sales by reseller in 2013", aw, p)
    assert a.status == "refused" and not p.calls


def test_dropped_filter_is_repaired_once_then_refused(aw: Path) -> None:
    dropped = NW_10.split(" WHERE ")[0]
    p = Scripted(dropped)
    a = ask(Q_NW, aw, p)
    assert a.status == "refused" and "does not apply" in a.text and len(p.calls) == 2
    p = Scripted(dropped, NW_10)
    a = ask(Q_NW, aw, p)
    assert a.status == "answered" and a.sql_repaired and a.rows == [[300.0]]


def test_sqlite_error_gets_one_repair_turn(aw: Path) -> None:
    # A metric NAME as a column is now rewritten by code (sql_writer.metric_expressions);
    # a column that does not exist still gets the SQLite repair turn. (The wrong column is not
    # in the metric's own expression: there the measure guard repairs it first, ADR-0034.)
    bad = NW_10.replace("ROUND(SUM(FactInternetSales.SalesAmount), 2) AS internet_sales",
                        "ROUND(SUM(FactInternetSales.SalesAmount), 2) AS internet_sales, "
                        "MAX(FactInternetSales.Revenue) AS latest")
    p = Scripted(bad, NW_10)
    a = ask(Q_NW, aw, p)
    assert a.status == "answered" and a.sql_repaired and len(p.calls) == 2
    assert any("no such column" in r for r in a.repair_reasons)
    p = Scripted(bad)
    assert ask(Q_NW, aw, p).status == "refused"


def test_multi_row_answer_is_model_written_and_checked(aw: Path) -> None:
    sql = ("SELECT DimSalesTerritory.SalesTerritoryRegion, ROUND(SUM(FactInternetSales.SalesAmount), "
           "2) AS internet_sales FROM FactInternetSales JOIN DimSalesTerritory ON "
           "FactInternetSales.SalesTerritoryKey = DimSalesTerritory.SalesTerritoryKey WHERE "
           "FactInternetSales.OrderDate BETWEEN '2013-01-01' AND '2014-12-31' GROUP BY 1")
    a = ask("Internet sales by sales territory region in 2013 and 2014", aw, Scripted(sql),
            FactsFakeProvider())
    assert a.status == "answered" and a.answer_mode == "model" and a.check["ok"]


def test_template_answer() -> None:
    assert template_answer("Internet sales (USD)", ["r", "s"], ["Northwest", 1234.5]) == \
        "Northwest: Internet sales (USD) 1,234.5."


def test_percent_metric_sentence_carries_its_unit_and_still_checks() -> None:
    """Prod showed "Gross margin (% of sales) 9.2" with no unit (9 Dec 2026)."""
    text = template_answer("Gross margin (% of sales)", ["n", "m"], ["Road Bikes", 9.21])
    assert text == "Road Bikes: Gross margin (% of sales) 9.21%."
    assert check_section(text, {"m": 9.21}).ok


def test_audit_log_is_hash_chained(aw: Path, tmp_path: Path) -> None:
    import hashlib
    log = tmp_path / "audit.jsonl"
    ask(Q_NW, aw, Scripted(NW_10), options=AskOptions(audit=log))
    ask("margin last month", aw, Scripted(NW_10), options=AskOptions(audit=log))
    lines = log.read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[0])["prev"] == "0" * 64
    assert json.loads(lines[1])["prev"] == hashlib.sha256(lines[0].encode()).hexdigest()
    assert [json.loads(x)["status"] for x in lines] == ["answered", "clarify"]


def test_series_answer_is_one_line_and_names_the_partial_months() -> None:
    """Dev showed twelve 'YYYY-MM: Total sales (USD) n.' sentences in a row (9 Dec 2026)."""
    from types import SimpleNamespace

    from agentic_reporting.agents.sales_chat.chat import series_answer
    lr = SimpleNamespace(time_grain={"unit": "month", "alias": "month"}, metrics=["sales"],
                         metric_definitions={"sales": {"label": "Total sales (USD)"}},
                         data_as_of="2013-11-29")
    rows = [["2013-09", 100.0], ["2013-10", 150.0], ["2013-11", 160.0], ["2013-12", 20.0]]
    res = SimpleNamespace(columns=["month", "total_sales"], rows=rows)
    assert series_answer(lr, res) == (
        "Total sales (USD) by month, 2013-09 to 2013-12: 430 in total; highest 150 in 2013-10; "
        "lowest 100 in 2013-09; latest full month 2013-10: 150, +50% on 2013-09. "
        "2013-11 and 2013-12 are partial: the data stops on 2013-11-29.")
    two = SimpleNamespace(columns=["month", "region", "total_sales"],
                          rows=[["2013-09", "A", 1.0], ["2013-10", "A", 2.0]])
    assert series_answer(lr, two) is None


def test_a_series_is_written_by_code_without_a_model_call() -> None:
    """The by-month chip took ~30 s: the model's series sentence failed the check (9 Dec 2026)."""
    from types import SimpleNamespace

    from agentic_reporting.agents.sales_chat.chat import Asked, ChatAnswer
    from agentic_reporting.agents.sales_chat.chat.model_sentence import Periods, answer_from_rows

    class NoCall:
        def complete(self, **kw: Any) -> LLMResponse:
            raise AssertionError("no model call for a one-metric series")

    lr = SimpleNamespace(time_grain={"unit": "month", "alias": "month"}, metrics=["sales"],
                         metric_definitions={"sales": {"label": "Total sales (USD)"}},
                         data_as_of="2013-11-29")
    res = SimpleNamespace(columns=["month", "total_sales"],
                          rows=[["2013-09", 100.0], ["2013-10", 150.0]])
    ans = ChatAnswer("answered", "Sales by month, 2013", "")
    answer_from_rows(ans, Asked("Sales by month, 2013", lr, [], ""), res, NoCall(), Periods())
    assert ans.answer_mode == "template" and ans.text.startswith("Total sales (USD) by month")


def test_many_groups_get_one_line_from_code_and_rankings_keep_the_model() -> None:
    """Mountain-200 by country: the model listed six countries with every decimal (9 Dec 2026)."""
    from types import SimpleNamespace

    from agentic_reporting.agents.sales_chat.chat import group_answer
    lr = SimpleNamespace(time_grain=None, metrics=["sales"], rank=None,
                         metric_definitions={"sales": {"label": "Total sales (USD)"}},
                         dimensions=[{"label": "sales territory country"}],
                         filters=[{"values": ["Mountain-200"]}])
    rows = [["Canada", 30.0], ["Germany", 10.0], ["France", 20.0], ["United States", 40.0]]
    res = SimpleNamespace(columns=["SalesTerritoryCountry", "total_sales"], rows=rows)
    q = "What were sales of Mountain-200 by sales territory country in 2013?"
    assert group_answer(lr, res, q) == (
        "Mountain-200: Total sales (USD) by sales territory country, 4 in all: highest United "
        "States 40, then Canada 30; lowest Germany 10; 100 in total.")
    assert group_answer(lr, res, "Top 5 countries by sales in 2013") is None
    assert group_answer(lr, SimpleNamespace(columns=res.columns, rows=rows[:3]), q) is None


def test_code_sets_the_resolved_dates_in_one_between() -> None:
    """Gemma wrote calendar December for "last month", kept it after the repair, and the answer
    was refused 2 of 3 (10 Dec 2026). Code owns the dates."""
    from agentic_reporting.agents.sales_chat.sql_writer import set_time_range
    tr = {"column": "FactInternetSales.OrderDate", "start": "2014-01-01", "end": "2014-01-28"}
    sql = ("SELECT SUM(FactInternetSales.SalesAmount) FROM FactInternetSales WHERE "
           "FactInternetSales.OrderDate BETWEEN '2013-12-01' AND '2013-12-31'")
    fixed, fixes = set_time_range(sql, tr)
    assert "BETWEEN '2014-01-01' AND '2014-01-28'" in fixed and fixes
    assert set_time_range(fixed, tr) == (fixed, [])              # already right: untouched
    two = sql + " OR FactInternetSales.OrderDate BETWEEN '2012-12-01' AND '2012-12-31'"
    assert set_time_range(two, tr) == (two, [])                  # two ranges: left to the check
