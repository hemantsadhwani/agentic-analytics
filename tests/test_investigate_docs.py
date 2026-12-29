"""The two document sources for investigations (specs/documents.yaml): one chunk per promotion,
and the data notes (specs/data_notes/adventureworks.md). Every data note is a fact about the
warehouse; each one is checked here with SQL, so a note can never drift from the data."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from agentic_reporting.data.documents import load_chunks

ROOT = Path(__file__).resolve().parent.parent
AW = ROOT / "samples" / "adventureworks.sqlite"
NOTES = ROOT / "specs" / "data_notes" / "adventureworks.md"
pytestmark = pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite")


def sql(q: str) -> list[tuple]:
    conn = sqlite3.connect(f"file:{AW.as_posix()}?mode=ro", uri=True)
    try:
        return conn.execute(q).fetchall()
    finally:
        conn.close()


def notes() -> dict[str, str]:
    chunks, _ = load_chunks(AW)
    return {c.title.split(", ", 1)[1]: c.text for c in chunks if c.source == "data_note"}


def months(table: str) -> set[str]:
    return {r[0] for r in sql(f"SELECT DISTINCT substr(OrderDate, 1, 7) FROM {table}")}


def test_promotion_chunks_one_per_row() -> None:
    chunks, _ = load_chunks(AW)
    promos = {c.id: c for c in chunks if c.source == "promotion"}
    assert len(promos) == sql("SELECT COUNT(*) FROM DimPromotion")[0][0] == 16
    c = promos["promotion:touring-1000-promotion"]
    assert c.title == "Promotion Touring-1000 Promotion"
    assert c.text == ("Type New Product, category Reseller, 20% discount, from 2012-12-28 to "
                      "2013-03-29.")
    assert c.entities == {"DimPromotion.EnglishPromotionName": "Touring-1000 Promotion"}


def test_data_notes_load_one_chunk_per_section() -> None:
    assert len(notes()) == NOTES.read_text(encoding="utf-8").count("\n## ") == 5


def test_data_notes_are_skipped_for_another_warehouse(sales_db: Path) -> None:
    chunks, _ = load_chunks(sales_db)
    assert not [c for c in chunks if c.source in ("data_note", "promotion")]


def test_note_reseller_data_ends_on_2013_11_29() -> None:
    text = notes()["Reseller data ends on 29 November 2013"]
    assert sql("SELECT MAX(OrderDate) FROM FactResellerSales")[0][0][:10] == "2013-11-29"
    assert "2013-11-29" in text


def test_note_internet_data_ends_on_2014_01_28_and_january_is_partial() -> None:
    text = notes()["Internet data ends on 28 January 2014"]
    assert sql("SELECT MIN(OrderDate), MAX(OrderDate) FROM FactInternetSales") == [
        ("2010-12-29", "2014-01-28")]
    assert "2014-01-28" in text and "29 Dec 2010" in text and "partial" in text


def test_note_months_with_no_reseller_orders() -> None:
    text = notes()["Months with no reseller orders"]
    every = {f"{y}-{m:02d}" for y in range(2011, 2015) for m in range(1, 13)
             if f"{y}-{m:02d}" <= "2014-01"}
    missing = sorted(every - months("FactResellerSales"))
    assert missing[:3] == ["2011-02", "2011-04", "2011-06"]
    assert all(m > "2013-11" for m in missing[3:]) and "2013-12" in missing
    assert "February 2011, April 2011 and June 2011" in text and "after November 2013" in text


def test_note_internet_accessories_and_clothing_start_in_december_2012() -> None:
    text = notes()["Internet sales of Accessories and Clothing start in December 2012"]
    first = dict(sql(
        "SELECT c.EnglishProductCategoryName, MIN(substr(f.OrderDate, 1, 7)) "
        "FROM FactInternetSales f JOIN DimProduct p ON f.ProductKey = p.ProductKey "
        "JOIN DimProductSubcategory s ON p.ProductSubcategoryKey = s.ProductSubcategoryKey "
        "JOIN DimProductCategory c ON s.ProductCategoryKey = c.ProductCategoryKey GROUP BY 1"))
    assert first == {"Accessories": "2012-12", "Bikes": "2010-12", "Clothing": "2012-12"}
    assert "December 2012" in text and "Components are never sold online" in text


def test_note_reseller_orders_on_one_or_two_days_a_month() -> None:
    text = notes()["Reseller orders are booked on one or two days a month"]
    days = dict(sql("SELECT substr(OrderDate, 1, 7), COUNT(DISTINCT OrderDate) "
                    "FROM FactResellerSales GROUP BY 1"))
    assert set(days.values()) == {1, 2}
    assert sorted(m for m, n in days.items() if n == 2) == [
        "2011-03", "2011-05", "2011-08", "2013-08", "2013-09", "2013-10", "2013-11"]
    assert "March, May and August 2011" in text
    assert "August, September, October and November 2013" in text
