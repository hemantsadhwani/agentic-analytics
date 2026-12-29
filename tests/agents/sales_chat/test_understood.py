"""Understood as: each word group of a question, what code read it as, and where that came from."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from test_chat import NW_10, Q_NW, SCHEMA, Scripted  # the same tiny warehouse

from agentic_reporting.agents.sales_chat.chat import ask
from agentic_reporting.agents.sales_chat.understood import (
    build_hierarchy,
    entity_line,
    metric_line,
    note_line,
    safe_hierarchy,
    understood,
)
from agentic_reporting.data.schema_graph import build_schema_graph, link
from agentic_reporting.data.values import build_value_index

# A subcategory table under the products, so a product model has a two-step roll-up.
EXTRA = """
CREATE TABLE DimProductCategory (ProductCategoryKey INTEGER PRIMARY KEY,
  EnglishProductCategoryName TEXT);
CREATE TABLE DimProductSubcategory (ProductSubcategoryKey INTEGER PRIMARY KEY,
  EnglishProductSubcategoryName TEXT,
  ProductCategoryKey INTEGER REFERENCES DimProductCategory(ProductCategoryKey));
INSERT INTO DimProductCategory VALUES (1,'Bikes');
INSERT INTO DimProductSubcategory VALUES (1,'Mountain Bikes',1),(2,'Road Bikes',1);
"""


@pytest.fixture
def aw(tmp_path: Path) -> Path:
    db = tmp_path / "aw.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(SCHEMA + EXTRA + """
ALTER TABLE DimProduct ADD COLUMN ProductSubcategoryKey INTEGER
  REFERENCES DimProductSubcategory(ProductSubcategoryKey);
UPDATE DimProduct SET ProductSubcategoryKey = ProductKey;
""")
    conn.commit()
    conn.close()
    return db


def _know(db: Path):
    g = build_schema_graph(db)
    return g, build_value_index(db, g)


def test_a_region_rolls_up_and_counts_its_parts(aw: Path) -> None:
    g, idx = _know(aw)
    h = build_hierarchy(aw, idx)
    [m] = [m for m in idx.match("sales in the Northwest") if m.value == "Northwest"]
    line = entity_line(m, h)
    assert line["source"] == "ontology" and line["meaning"] == "Northwest"
    assert "part of United States (sales territory country), then North America" in line["detail"]
    [eu] = idx.match("sales in Europe")
    assert entity_line(eu, h)["detail"] == "sales territory group · 1 sales territory country"


def test_a_model_climbs_subcategory_then_category(aw: Path) -> None:
    g, idx = _know(aw)
    h = build_hierarchy(aw, idx)
    m = next(m for m in idx.match("sales of Mountain-200") if m.column == "DimProduct.ModelName")
    assert entity_line(m, h)["detail"] == (
        "product model · part of Mountain Bikes (product subcategory), then Bikes "
        "(product category) · 1 product")


def test_two_parents_show_no_parent(aw: Path) -> None:
    """A value with two parents shows neither: a roll-up is shown only when it is the one."""
    conn = sqlite3.connect(aw)
    conn.execute("INSERT INTO DimSalesTerritory VALUES (4,'Northwest','Canada','North America')")
    conn.commit()
    conn.close()
    g, idx = _know(aw)
    h = build_hierarchy(aw, idx)
    [m] = [m for m in idx.match("sales in the Northwest") if m.value == "Northwest"]
    assert "part of" not in entity_line(m, h)["detail"]


def test_the_metric_line_uses_the_users_words_and_the_governed_definition(aw: Path) -> None:
    g, _ = _know(aw)
    line = metric_line(link("What were sales last month?", g))
    assert line == {"words": "sales", "meaning": "Total sales (USD)",
                    "detail": line["detail"], "source": "governed metric"}
    assert line["detail"].startswith("Sales amount of internet and reseller orders together")
    chosen = metric_line(link("margin last month", g, metric="gross_margin_pct"))
    assert chosen is not None and chosen["words"] == "margin (your choice)"


def test_an_answer_carries_its_lines_in_question_order(aw: Path) -> None:
    a = ask(Q_NW, aw, Scripted(NW_10))
    assert a.status == "answered"
    assert [(u["source"], u["meaning"]) for u in a.understood] == [
        ("governed metric", "Internet sales (USD)"),
        ("ontology", "Mountain-200 Black, 38"),
        ("ontology", "Northwest"),
        ("time rule", "2014-01-19 to 2014-01-28")]
    assert a.understood[1]["detail"].startswith("product · part of Mountain Bikes")
    assert a.understood[3]["words"] == "last 10 days"


def test_a_clarifying_question_has_no_lines(aw: Path) -> None:
    a = ask("margin last month", aw, Scripted(NW_10))
    assert a.status == "clarify" and a.understood == []


def test_the_lines_never_change_the_answer(aw: Path) -> None:
    """Roll-ups that cannot be read cost the roll-ups, not the answer."""
    _, idx = _know(aw)
    assert safe_hierarchy(aw.parent / "missing.sqlite", idx) is None
    assert safe_hierarchy(None, idx) is None
    g, idx = _know(aw)
    lr = link(Q_NW, g, filter_columns=[m.column for m in idx.match(Q_NW)])
    lines = understood(lr, idx.match(Q_NW), None, None, None)
    assert lines[1]["detail"] == "product"                  # no hierarchy: the kind only


def test_a_read_as_note_becomes_a_line() -> None:
    assert note_line("'next quarter' read as 3 month(s) after 2014-01, the last month") == [
        {"words": "next quarter", "meaning": "3 month(s) after 2014-01, the last month",
         "detail": "", "source": "time rule"}]
    assert note_line(None) == [] and note_line("no pattern here") == []


def test_time_rules_are_said_in_plain_words() -> None:
    from agentic_reporting.agents.sales_chat.understood import _rule
    assert _rule("the anchor's calendar quarter, up to the anchor") == (
        "the data's latest calendar quarter, up to the last date in the data")
    assert _rule("the calendar month before the anchor's") == (
        "the calendar month before the one holding the last date in the data")
    assert _rule("the anchor day") == "the last date in the data"
    assert _rule("whole calendar year(s)") == "whole calendar year(s)"


def test_own_words_name_each_word_once() -> None:
    """Dev showed "sales sales" for "sales of Mountain-200 by sales territory country" (9 Dec)."""
    from agentic_reporting.agents.sales_chat.understood import _own_words
    q = "What were sales of Mountain-200 by sales territory country in 2013?"
    assert _own_words(q, "total sales") == "sales"
