"""The real AdventureWorks files through the sales pipeline, beside today's database.

Skipped when the files are not there (they are git-ignored). The expected counts are written here and
also read from today's database, so neither side can move alone. No rule may hold back a real row: a
row in quarantine would change the live totals, and that is the owner's decision, not this test's.
"""

from __future__ import annotations

import shutil
import sqlite3
from decimal import Decimal

import pytest
import sales_helpers as company

from eval.sales_gold_eval import compare_answers, compare_monthly, compare_table, gold_run, problems
from sales_pipeline.contract import load_contract
from sales_pipeline.contract_page import PAGE, render
from sales_pipeline.monthly import load_metrics
from sales_pipeline.parquet import read_table, table_key
from sales_pipeline.today_db import build_today_db
from samples.load_adventureworks import CACHE, DEFAULT_DB, SCHEMA

needs_the_files = pytest.mark.skipif(
    not (DEFAULT_DB.is_file() and (CACHE / "FactResellerSales.csv").is_file()),
    reason="AdventureWorks is not present (python samples/load_adventureworks.py)")

ROWS = {"FactInternetSales": 60_398, "FactResellerSales": 60_855, "FactInternetSalesReason": 64_515}


@pytest.fixture(scope="module")
def real(tmp_path_factory):
    folder = tmp_path_factory.mktemp("sales")
    store, state = gold_run(folder / "store")
    gold = build_today_db(store, load_contract(), state["version"], folder / "from_gold.sqlite")
    return store, state["version"], gold


def _today(sql: str) -> list[tuple]:
    con = sqlite3.connect(DEFAULT_DB)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


@needs_the_files
def test_every_real_sale_reaches_gold_and_none_waits(real):
    store, version, _ = real
    assert {table: _today(f"SELECT COUNT(*) FROM {table}")[0][0] for table in ROWS} == ROWS
    channels = read_table(store, table_key("gold", version, "fact_sales"), ["channel"])["channel"].to_pylist()
    assert len(channels) == 121_253
    assert (channels.count("Internet"), channels.count("Reseller")) == (60_398, 60_855)
    assert len(company.rows(store, "gold", "fact_sales_reason", version)) == 64_515
    assert company.rows(store, "silver", "sales_quarantine", version) == []
    assert company.rows(store, "silver", "sales_repeats", version) == []


@needs_the_files
def test_the_golden_questions_get_the_same_answers_from_gold(real):
    found = compare_answers(DEFAULT_DB, real[2])
    assert (found["answered_questions"], found["queries_run"]) == (27, 35)
    assert found["different_answers"] == []


@needs_the_files
def test_the_comparison_can_fail(real, tmp_path):
    """One sale of 2013 made a hundred dollars larger must change golden answers."""
    wrong = tmp_path / "wrong.sqlite"
    shutil.copy(real[2], wrong)
    con = sqlite3.connect(wrong)
    con.execute("UPDATE FactInternetSales SET SalesAmount = SalesAmount + 100 WHERE rowid = "
                "(SELECT MIN(rowid) FROM FactInternetSales WHERE OrderDate = '2013-06-15')")
    con.commit()
    con.close()
    assert compare_answers(DEFAULT_DB, wrong)["different_answers"]
    assert compare_table(DEFAULT_DB, wrong, "FactInternetSales")["different_cells"] == {"SalesAmount": 1}


@needs_the_files
@pytest.mark.parametrize("table", list(SCHEMA))
def test_every_cell_of_todays_tables_comes_back_from_gold(real, table):
    found = compare_table(DEFAULT_DB, real[2], table)
    assert found["same_columns"] and found["rows_today"] == found["rows_gold"]
    assert found["different_cells"] == {}


@needs_the_files
def test_month_totals_agree_with_todays_formulas_to_the_cent(real):
    """Today adds floating-point numbers, so an exact half cent can round the other way there."""
    store, version, _ = real
    found = compare_monthly(DEFAULT_DB, store, load_contract(), version)
    assert found["same_groups"] and found["groups_gold"] == 6_618
    assert set(found["different_values"]) <= {"total_sales", "total_gross_margin"}
    assert all(Decimal(gap) <= Decimal("0.01") for gap in found["largest_difference"].values())


# --- the contract releases 4 and 6 build on --------------------------------------------------------

def test_every_column_of_todays_database_has_a_gold_column():
    contract = load_contract()
    for source_table, spec in SCHEMA.items():
        table = contract.table_of_file(source_table)
        assert {name for name, _ in spec["cols"]} <= {c.source for c in table.columns}, source_table


def test_the_contract_page_is_the_contract():
    assert PAGE.read_text(encoding="utf-8") == render(load_contract())


def test_month_formulas_are_names_of_governed_metrics_never_sql():
    governed = {m.name: m for m in load_metrics()}
    columns = [c for c in load_contract().monthly_sales.columns if c.metric]
    assert {c.metric for c in columns} == {m.name for m in governed.values() if m.table == "FactSales"}


def test_run_records_have_exactly_the_contracts_columns(tmp_path):
    from sales_pipeline.run import run
    from sales_pipeline.storage import get_json
    pipeline = company.settings(tmp_path)
    run(pipeline)
    for name, table in pipeline.contract.ops_tables.items():
        key = pipeline.store.keys(f"ops/{name}/")[0]
        assert set(get_json(pipeline.store, key)) == {c.name for c in table.columns}


def _clean_report() -> dict:
    return {"answers": {"different_answers": []}, "quarantined": 0, "repeats": 0,
            "tables": [{"table": "DimDate", "rows_today": 2, "rows_gold": 2, "same_columns": True,
                        "different_cells": {}}],
            "monthly_sales": {"same_groups": True, "largest_difference": {"total_sales": "0.01"}}}


def test_the_comparison_fails_for_every_kind_of_difference():
    assert problems(_clean_report()) == []
    for part, change in (("answers", {"different_answers": [{"question": "q"}]}),
                         ("tables", {"different_cells": {"DateKey": 1}}), ("tables", {"rows_gold": 1}),
                         ("tables", {"same_columns": False}), ("monthly_sales", {"same_groups": False}),
                         ("monthly_sales", {"largest_difference": {"total_sales": "0.02"}})):
        report = _clean_report()
        (report["tables"][0] if part == "tables" else report[part]).update(change)
        assert len(problems(report)) == 1, change
    assert len(problems({**_clean_report(), "quarantined": 1})) == 1
