"""The ontology spine on a tiny offline database (ADR-0014, ADR-0015).

One sales view (``FactSales``), declared joins, company totals as the default meaning of a
plain word, the read-only authorizer through a view, the "complete through" anchor, and
two-period questions answered by one model-written query plus code.

The tiny database is ``test_chat.SCHEMA`` (which already has the view) plus a few 2012 and
2013 lines, so last year has numbers to compare with.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_chat import SCHEMA, Scripted

from agentic_reporting.agents.sales_chat.chat import AskOptions, ask, render
from agentic_reporting.api.demo_api import public
from agentic_reporting.core.providers.fake import FactsFakeProvider
from agentic_reporting.data.query import run_query
from agentic_reporting.data.schema_graph import Dataset, Metric, build_schema_graph, link, load_datasets
from samples.load_adventureworks import SALES_VIEW_COLUMNS, add_views, create_views

# Northwest is territory 1, Canada territory 2. Reseller data ends 2013-11-29, internet
# data 2014-01-28 (test_chat.SCHEMA), so "this quarter" for a company total is
# 2013-10-01..2013-11-29 and "last year" for it is 2012-10-01..2012-11-29.
EXTRA = """
INSERT INTO FactResellerSales VALUES (1,1,1,'SO8',2,300.0,200.0,'2012-11-10'),
  (2,1,2,'SO7',1,800.0,500.0,'2012-10-05'), (2,1,2,'SO10',1,90.0,60.0,'2013-10-15');
INSERT INTO FactInternetSales VALUES (1,1,1,'SO6',1,120.0,70.0,'2012-11-20');
"""
NOW, BEFORE = "BETWEEN '2013-10-01' AND '2013-11-29'", "BETWEEN '2012-10-01' AND '2012-11-29'"
JOIN_T = ("FROM FactSales JOIN DimSalesTerritory ON FactSales.SalesTerritoryKey = "
          "DimSalesTerritory.SalesTerritoryKey")
MARGIN = "ROUND(SUM(FactSales.SalesAmount - FactSales.TotalProductCost), 2) AS total_gross_margin"
SALES = "ROUND(SUM(FactSales.SalesAmount), 2) AS total_sales"
NW_PROFIT = (f"SELECT {MARGIN} {JOIN_T} WHERE DimSalesTerritory.SalesTerritoryRegion = "
             f"'Northwest' AND FactSales.OrderDate {NOW}")
BY_REGION = (f"SELECT DimSalesTerritory.SalesTerritoryRegion, {SALES} {JOIN_T} WHERE "
             f"FactSales.OrderDate {NOW} GROUP BY 1 ORDER BY 2 DESC")


def _db(path: Path, script: str) -> Path:
    conn = sqlite3.connect(path)
    conn.executescript(script)
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return _db(tmp_path / "spine.sqlite", SCHEMA + EXTRA)


@pytest.fixture
def no_view(tmp_path: Path) -> Path:
    return _db(tmp_path / "noview.sqlite", SCHEMA.split("CREATE VIEW")[0])


# --- A1: the view -------------------------------------------------------------------------

def test_the_loader_view_is_both_channels_and_safe_to_recreate(tmp_path: Path) -> None:
    cols = ", ".join(f'"{c}"' for c in SALES_VIEW_COLUMNS)
    path = _db(tmp_path / "v.sqlite", f'CREATE TABLE "FactInternetSales" ({cols}); '
               f'CREATE TABLE "FactResellerSales" ({cols});')
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO FactInternetSales (SalesAmount) VALUES (10)")
    conn.execute("INSERT INTO FactResellerSales (SalesAmount) VALUES (5)")
    create_views(conn)
    create_views(conn)                                    # DROP VIEW IF EXISTS first
    conn.commit()
    assert [r[1] for r in conn.execute("PRAGMA table_info(FactSales)")] == [
        "Channel", *SALES_VIEW_COLUMNS]
    assert conn.execute("SELECT Channel, SalesAmount FROM FactSales ORDER BY 1").fetchall() == [
        ("Internet", 10.0), ("Reseller", 5.0)]
    conn.close()
    assert add_views(path) == path                        # the --views-only path
    with pytest.raises(SystemExit):
        add_views(tmp_path / "missing.sqlite")


# --- A2: datasets, totals, default meaning -------------------------------------------------

def test_dataset_spec_is_strict(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        Dataset.model_validate({"name": "V", "description": "d", "extra": 1})
    with pytest.raises(ValidationError):
        Dataset.model_validate({"name": "V", "description": "d", "joins": [["V", "D.k"]]})
    bad = tmp_path / "m.yaml"
    bad.write_text("datasets:\n  - name: V\n    description: d\n    joins: [[W.k, D.k]]\n",
                   encoding="utf-8")
    with pytest.raises(ValueError, match="must start from the dataset"):
        load_datasets(bad)
    with pytest.raises(ValidationError):
        Metric.model_validate({"name": "m", "label": "M", "table": "t", "expression": "SUM(t.x)",
                               "grain": "g", "derives_from": ["t.x"], "owner": "o",
                               "description": "d", "unit": "euros"})


def test_the_view_is_a_table_with_declared_joins(db: Path) -> None:
    g = build_schema_graph(db)
    assert g.nodes["table:FactSales"]["view"] and not g.nodes["table:FactInternetSales"]["view"]
    declared = {(d["left_table"], d["left_column"], d["right_table"])
                for _, d in g.nodes(data=True) if d["kind"] == "join" and d["source"] == "declared"}
    assert declared == {("FactSales", "ProductKey", "DimProduct"),
                        ("FactSales", "SalesTerritoryKey", "DimSalesTerritory")}  # others absent
    assert [d["name"] for d in g.graph["datasets"]] == ["FactSales"]
    assert {"total_sales", "total_gross_margin", "gross_margin_pct"} <= {
        d["name"] for _, d in g.nodes(data=True) if d["kind"] == "metric"}


def test_no_view_no_dataset_no_totals(no_view: Path) -> None:
    g = build_schema_graph(no_view)
    names = {d["name"] for _, d in g.nodes(data=True) if d["kind"] == "metric"}
    assert g.graph["datasets"] == [] and "total_sales" not in names and "internet_sales" in names


@pytest.mark.parametrize("q, metric", [
    ("sales last month", "total_sales"), ("revenue in 2013", "total_sales"),
    ("turnover in 2013", "total_sales"), ("orders in 2013", "total_orders"),
    ("units in 2013", "total_units"), ("units sold in 2013", "total_units"),
    ("profit in 2013", "total_gross_margin"), ("gross profit in 2013", "total_gross_margin"),
    ("gross margin in 2013", "total_gross_margin"), ("profit margin in 2013", "gross_margin_pct"),
    ("gross margin percent in 2013", "gross_margin_pct"),
    # a channel word picks the channel: the longer phrase wins
    ("internet sales last month", "internet_sales"), ("reseller sales in 2013", "reseller_sales"),
    ("internet profit in 2013", "internet_gross_margin"), ("reseller units", "reseller_units"),
    ("online orders in 2013", "internet_orders"),
])
def test_a_plain_word_means_the_company_total(db: Path, q: str, metric: str) -> None:
    lr = link(q, build_schema_graph(db))
    assert lr.metrics[0] == metric and not lr.clarify


def test_the_one_ambiguity_left_is_a_bare_margin(db: Path) -> None:
    lr = link("margin in 2013", build_schema_graph(db))
    assert {o["metric"] for o in lr.clarify["options"]} == {"total_gross_margin", "gross_margin_pct"}


def test_profit_is_explained_as_gross_margin(db: Path) -> None:
    a = ask("What was the profit in the Northwest this quarter?", db, Scripted(NW_PROFIT,
            metric="total_gross_margin"))
    assert a.status == "answered" and a.rows == [[50.0]]
    assert any("no operating costs" in s.lower() for s in a.assumptions)


def test_total_sales_by_reseller_is_a_fan_trap(db: Path) -> None:
    p = Scripted("SELECT 1")
    lr = link("total sales by reseller", build_schema_graph(db))
    assert lr.metrics[0] == "total_sales" and "DimReseller" in lr.unreachable
    a = ask("Total sales by reseller in 2013", db, p)
    assert a.status == "refused" and not p.calls and "DimReseller" in a.text


# --- A3: the authorizer reads through an allowed view only ---------------------------------

def test_authorizer_allows_reads_through_an_allowed_view(db: Path) -> None:
    only = frozenset({"FactSales"})
    assert run_query(db, "SELECT COUNT(*) FROM FactSales", allowed_tables=only).rows == [[9]]
    for sql in ("SELECT SUM(SalesAmount) FROM FactInternetSales",     # under the view, directly
                "SELECT COUNT(*) FROM DimProduct",                     # another table
                "SELECT COUNT(*) FROM FactSales JOIN DimProduct USING (ProductKey)"):
        with pytest.raises(sqlite3.DatabaseError):
            run_query(db, sql, allowed_tables=only)


# --- A4: complete through ------------------------------------------------------------------

def test_a_combined_metric_is_anchored_on_the_earliest_last_date(db: Path) -> None:
    a = ask("What was the profit in the Northwest this quarter?", db, Scripted(NW_PROFIT,
            metric="total_gross_margin"))
    assert a.data_as_of == "2013-11-29"
    assert a.time_range["start"] == "2013-10-01" and a.time_range["end"] == "2013-11-29"
    assert ("reseller data ends on 2013-11-29, internet data on 2014-01-28; combined numbers "
            "stop at 2013-11-29") in a.assumptions


def test_a_one_channel_metric_keeps_its_own_last_date(db: Path) -> None:
    sql = ("SELECT ROUND(SUM(FactInternetSales.SalesAmount), 2) AS internet_sales FROM "
           "FactInternetSales WHERE FactInternetSales.OrderDate BETWEEN '2014-01-01' AND '2014-01-28'")
    a = ask("Internet sales last month", db, Scripted(sql))
    assert a.data_as_of == "2014-01-28" and not any("combined" in s for s in a.assumptions)


def test_a_range_past_the_complete_date_says_what_is_missing(db: Path) -> None:
    sql = (f"SELECT {SALES} FROM FactSales WHERE FactSales.OrderDate "
           "BETWEEN '2013-01-01' AND '2013-12-31'")
    a = ask("Sales in 2013", db, Scripted(sql, metric="total_sales"))
    assert any("runs past 2013-11-29" in s and "reseller data after 2013-11-29" in s
               for s in a.assumptions)


# --- A6: two periods: one query from the model, the rest in code ----------------------------

def test_one_row_comparison_is_a_template_sentence(db: Path, tmp_path: Path) -> None:
    p, log = Scripted(NW_PROFIT, metric="total_gross_margin"), tmp_path / "audit.jsonl"
    a = ask("What was the profit in the Northwest this quarter vs last year?", db, p,
            options=AskOptions(audit=log))
    assert a.status == "answered" and len(p.calls) == 1               # ONE model call
    assert a.columns == ["total_gross_margin", "total_gross_margin_earlier", "change",
                         "change_pct"]
    assert a.rows == [[50.0, 150.0, -100.0, -66.7]] and a.answer_mode == "template"
    assert a.text == ("Northwest: Total gross margin (USD) 50 from 2013-10-01 to 2013-11-29; "
                      "150 from 2012-10-01 to 2012-11-29; change -100 (-66.7%).")
    assert a.compare["relation"] == "year_earlier" and BEFORE in a.compare["second_sql"]
    assert any("[rule: year_earlier]" in s for s in a.assumptions)
    rec = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert rec["compare"] == {"relation": "year_earlier",
                              "second_range": ["2012-10-01", "2012-11-29"],
                              "second_sql_sha256": hashlib.sha256(
                                  a.compare["second_sql"].encode()).hexdigest()}
    assert "second period: 2012-10-01 to 2012-11-29" in render(a)
    json.dumps(public(a))                                  # the demo API still serialises it


def test_a_breakdown_is_model_written_and_checked(db: Path) -> None:
    a = ask("Total sales by sales territory region this quarter vs last year", db,
            Scripted(BY_REGION, metric="total_sales"), FactsFakeProvider())
    assert a.status == "answered" and a.answer_mode == "model" and a.check["ok"]
    assert a.rows == [["Northwest", 500.0, 420.0, 80.0, 19.0], ["Canada", 90.0, 800.0, -710.0, -88.8]]


def test_top_n_drops_the_limit_for_the_earlier_period(db: Path) -> None:
    a = ask("Top 1 sales territory region by total sales this quarter vs last year", db,
            Scripted(BY_REGION + " LIMIT 1", metric="total_sales"))
    assert "LIMIT" not in a.compare["second_sql"]
    # last year's leader was Canada (800); kept, the LIMIT would leave Northwest with no value
    assert a.rows == [["Northwest", 500.0, 420.0, 80.0, 19.0]]


def test_a_month_by_month_list_is_refused(db: Path) -> None:
    sql = (f"SELECT substr(FactSales.OrderDate, 1, 7) AS month, {SALES} FROM FactSales "
           f"WHERE FactSales.OrderDate {NOW} GROUP BY 1")
    a = ask("Total sales by month this quarter vs last year", db, Scripted(sql, metric="total_sales"))
    assert a.status == "refused" and "not a month-by-month list" in a.text and not a.rows


def test_an_extra_date_literal_is_refused(db: Path) -> None:
    sql = NW_PROFIT + " AND FactSales.OrderDate >= '2013-10-15'"
    a = ask("What was the profit in the Northwest this quarter vs last year?", db,
            Scripted(sql, metric="total_gross_margin"))
    assert a.status == "refused" and "would not move" in a.text


def test_a_percent_metric_changes_in_points(db: Path) -> None:
    sql = ("SELECT ROUND(100.0 * SUM(FactSales.SalesAmount - FactSales.TotalProductCost) / "
           f"SUM(FactSales.SalesAmount), 1) AS gross_margin_pct {JOIN_T} WHERE "
           f"DimSalesTerritory.SalesTerritoryRegion = 'Northwest' AND FactSales.OrderDate {NOW}")
    a = ask("Gross margin percent in the Northwest this quarter vs last year", db,
            Scripted(sql, metric="gross_margin_pct"))
    assert a.columns[-1] == "change_pts" and a.rows == [[10.0, 35.7, -25.7]]
    assert "change -25.7 percentage points" in a.text


def test_and_last_year_asks_back_and_both_rephrasings_answer(db: Path) -> None:
    q = "What was the profit in the Northwest this quarter and last year?"
    p = Scripted(NW_PROFIT, metric="total_gross_margin")
    a = ask(q, db, p)
    assert a.status == "clarify" and not p.calls
    same, whole = (o["rephrase"] for o in a.options)
    assert same == "What was the profit in the Northwest this quarter vs the same period last year?"
    assert whole == "What was the profit in the Northwest this quarter and 2012?"
    a = ask(same, db, p)
    assert a.compare["relation"] == "year_earlier" and a.rows == [[50.0, 150.0, -100.0, -66.7]]
    a = ask(whole, db, p)
    assert a.compare["relation"] == "separate" and a.columns == [
        "total_gross_margin", "total_gross_margin_earlier"]
    assert a.rows == [[50.0, 150.0]] and "change" not in a.text      # NW 2012: 100 + 50
