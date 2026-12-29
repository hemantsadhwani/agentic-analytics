"""The clash check (ADR-0048): a price or sales number that disagrees with our data. Code only."""

from __future__ import annotations

import contextlib
import shutil
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from agentic_reporting.data.documents import Chunk, load_chunks
from agentic_reporting.data.ingest import clash
from agentic_reporting.data.ingest.our_numbers import load

DB = Path(__file__).resolve().parent.parent / "samples" / "adventureworks.sqlite"
pytestmark = pytest.mark.skipif(not DB.is_file(), reason="needs samples/adventureworks.sqlite")


def clashes(*texts: str) -> list[clash.Clash]:
    chunks = [Chunk(id=f"doc:x:p1:t{n}", source="doc", title="A document, page 1", text=text)
              for n, text in enumerate(texts)]
    return clash.find_clashes(chunks, load(DB))


@pytest.mark.parametrize("text", [
    "Product: Mountain-200 Black, 38; Number: BK-M68B-38; List price: 229.49; Dealer price: 1,376.99.",
    "Product: Mountain-200 Black, 38; List price: $1.",
    "The list price of the Mountain-200 Black, 38 is $1,999.00.",
    "The BK-M68B-38 costs $5.",
    "bk-m68b-38 costs $5 in our shops.",
    "Internet sales in 2012 were $9.9 million.",
    "In 2012, internet sales were $58,424,851.95, a record.",
    "Internet sales in France in 2013 were $3.2 million.",
    "Year: 2012; Internet sales: 9,842,485.20.",
    "Total sales in 2012 were $7 million.",
    # a period in two columns, and money that is plainly money
    "Quarter: Q1; Year: 2012; Internet sales: 5,842,485.20.",
    "Year: 2012; Month: March; Internet sales: 9,373,483.01.",
    "Year: 2012; Quarter: 1; Internet sales: $9,000,000.",
    "Year: 2012; Internet sales (USD): 9,842,485.",
])
def test_a_number_that_disagrees_is_found(text: str) -> None:
    found = clashes(text)
    assert len(found) == 1 and found[0].chunk == "doc:x:p1:t0" and found[0].ours


@pytest.mark.parametrize("text", [
    # right
    "Product: Mountain-200 Black, 38; Number: BK-M68B-38; List price: 2,294.99; Dealer price: 1,376.99.",
    "Number: BK-M68B-38; List price: 2,049.10.",                             # an earlier price of ours
    "The list price of the Mountain-200 Black, 38 is $2,295.",               # rounded
    "The Mountain-200 Black, 38 costs $2,294.99.",
    "Internet sales in 2012 were $5.84 million.",
    "Internet sales in 2012 were about $6 million.",
    "Sales in 2012 were $5.8 million.",                                      # may mean the internet only
    "Internet sales in France in 2013 were $1.58 million, up on the year before.",
    "Year: 2012; Internet sales: 5,842,485.20.",
    # another price, or not a price of ours
    "The Sport-100 is on sale and costs $20 until Friday.",
    "Fitting the Sport-100 costs $15.",
    "The Sport-100 costs $15 with a new bike.",
    "The Falcon helmet costs $15.",
    "The list price of the Sport-100 was $50.",
    "Product: Pump; Number: ZZ-0001; List price: 1.00.",
    "Product: Sport-100; Price: on request.",
    "The Sport-100 sold 400 pieces, and one shop spent $90 on posters.",
    # words that are also names of ours: only a number or a full name of two words or more counts
    "A new chain costs $15 in most shops.",
    "The Sport-100 costs $5.",
    "A patch kit costs $5.",
    "A cable lock costs $90 in most shops.",
    "Front brakes sell for $300 elsewhere, and ours are priced at $5.",
    # a number written another way
    "The list price of BK-M68B-38 is $2.294,99.",
    "The list price of BK-M68B-38 is 2.294,99 USD.",
    "The list price of BK-M68B-38 is $2.294.",
    "Number: BK-M68B-38; List price: 2.294.",
    "Internet sales in 2012 were $5.842.485,20.",
    # true figures of a part of the year, and periods or units that are not clear
    "Quarter: Q1; Year: 2012; Internet sales: 1,375,841.32.",
    "Year: 2012; Quarter: Q1; Internet sales: 1,375,841.32.",
    "Month: March; Year: 2012; Internet sales: 373,483.01.",
    "Year: 2012; Month: 3; Internet sales: 373,483.01.",
    "Year: 2012; Quarter: Q1; Month: March; Internet sales: 373,483.01.",
    "Quarter: Q1; Internet sales: 1,000,000.00.",
    "Year: 2012; Quarter: first half; Internet sales: 1,000,000.00.",
    "Year: 2012; Month: 2013-03; Internet sales: 1,000,000.00.",
    "Year: 2012; Period: to date; Internet sales: 1,000,000.00.",
    "Year: 2012; Sales: 3,397.",
    "Year: 2012; Internet sales: 5.8.",
    "Year: 2012; Internet sales: 60,398.",
    # sales we cannot compare
    "Internet sales in 2014 were $90 million.",                              # we hold January only
    "Reseller sales in 2013 were $90 million.",                              # we hold data to 29 November
    "Internet sales in 2009 were $90 million.",
    "The target for internet sales in 2012 was $90 million.",
    "Internet sales in 2012 were $90 million including tax.",
    "Internet sales in Japan in 2012 were $90 million.",
    "Year: 2012; Store: Oslo; Internet sales: 12.00.",
])
def test_no_false_alarm(text: str) -> None:
    assert clashes(text) == []


WRONG = "Number: BK-M68B-38; List price: 1.00."


@pytest.mark.parametrize("other", ["Prices in EUR on request.", "See the CAD drawing on page 4.",
                                   "Number: BK-M68B-38; Price in euros: 900.00."])
def test_another_currency_elsewhere_does_not_switch_the_check_off(other: str) -> None:
    assert [c.stated for c in clashes(WRONG, other)] == ["1.00"]
    assert [c.stated for c in clashes(f"{other}\n{WRONG}")] == ["1.00"]


@pytest.mark.parametrize("text", ["Number: BK-M68B-38; List price: 1.00; Currency: EUR.",
                                  "The list price of BK-M68B-38 is $1.00, or 0.90 euros."])
def test_another_currency_in_the_same_row_or_sentence_does(text: str) -> None:
    assert clashes(text) == []


def in_document(*headings: str, table: str = "Bikes") -> list:
    """One wrong price in a table of a real chunked document: its title, then the headings above the table."""
    from agentic_reporting.data.ingest.chunker import chunk
    from agentic_reporting.data.ingest.model import Element, Page, ParsedDoc
    above = [Element(kind="heading", page=2, text=text, level=n) for n, text in enumerate(headings, 1)]
    rows = Element(kind="table", page=2, text=table, header=["Number", "List price"],
                   rows=[["BK-M68B-38", "1.00"]])
    page = Page(number=2, kind="digital", width=595, height=842, hash="h", elements=[*above, rows])
    doc = ParsedDoc(doc_id="x", sha256="0" * 64, parser="own@1", pages=[page])
    return clash.find_clashes(chunk(doc, title=" ".join(headings[0].split())[:120]), load(DB))


@pytest.mark.parametrize(("headings", "table"), [
    (["Price list", "Export prices (EUR)"], "Bikes"), (["Price list"], "Prices in euros"),
    (["Price list", "Bikes", "In INR"], "Bikes")])
def test_another_currency_in_the_heading_of_a_table_does(headings: list[str], table: str) -> None:
    assert in_document(*headings, table=table) == []


@pytest.mark.parametrize("title", ["Price list EUR and USD", "India price list INR",
                                   "Price list, page 2, EUR", "Price list, page 1, table EUR > Bikes",
                                   "EUR " + "price list " * 20 + "INR"])
def test_a_currency_in_the_title_of_the_document_does_not_silence_every_row(title: str) -> None:
    for headings in ([title], [title, "Bikes"]):
        found = in_document(*headings)
        assert [c.stated for c in found] == ["1.00"]
        assert "title names another currency (" in found[0].to_dict()["note"]


def test_a_clash_under_a_plain_title_has_no_note() -> None:
    assert "note" not in in_document("Price list", "Bikes")[0].to_dict()


@pytest.mark.parametrize("line", [f"{WRONG} Shipping to Europe is 20 EUR.",
                                  f"{WRONG} Ask us. Rupees are fine.",
                                  f"Also sold in euros. {WRONG}", f"{WRONG} It ships free."])
def test_a_currency_in_another_sentence_of_the_line_does_not_silence_the_row(line: str) -> None:
    assert [c.stated for c in clashes(line)] == ["1.00"]


def test_a_sentence_inside_a_cell_does_not_cut_the_row() -> None:
    assert [c.stated for c in clashes("Number: BK-M68B-38; Note: Light. Fast; List price: 1.00.")] == ["1.00"]
    assert clashes("Number: BK-M68B-38; List price: 1.00; Note: For Europe. Price in EUR.") == []


def test_the_clash_says_what_was_stated_and_what_we_hold() -> None:
    found = clashes("Number: BK-M68B-38; List price: 1.00.")[0]
    assert found.to_dict() == {"chunk": "doc:x:p1:t0", "what": "list price of BK-M68B-38", "stated": "1.00",
                               "ours": ["2,049.10", "2,294.99"]}


def test_our_own_texts_raise_no_clash() -> None:
    chunks, _ = load_chunks(DB)
    assert clash.find_clashes(chunks, load(DB)) == []


@pytest.mark.parametrize(("text", "first", "last"), [
    ("2012", date(2012, 1, 1), date(2012, 12, 31)),
    ("February 2012", date(2012, 2, 1), date(2012, 2, 29)),
    ("December 2012", date(2012, 12, 1), date(2012, 12, 31)),
    ("Q4 2012", date(2012, 10, 1), date(2012, 12, 31)),
    ("the second quarter of 2012", date(2012, 4, 1), date(2012, 6, 30)),
    ("2012-03", date(2012, 3, 1), date(2012, 3, 31)),
])
def test_periods(text: str, first: date, last: date) -> None:
    assert clash.period_of(text) == (first, last)


def test_words_that_are_no_period() -> None:
    assert clash.period_of("spring 2012") is None and clash.period_of("last year") is None


def test_every_price_of_ours_agrees_and_ten_times_that_price_does_not() -> None:
    ours = load(DB)
    kinds = ("list price", "dealer price", "standard cost")
    right, wrong, prices = [], [], 0
    for number in sorted(ours.numbers):
        for kind in kinds:
            for price in ours.prices[number][kind]:
                prices += 1
                right.append(f"Number: {number.upper()}; {kind.capitalize()}: {price:,.2f}.")
                wrong.append(f"Number: {number.upper()}; {kind.capitalize()}: {price * 10:,.2f}.")
    assert clashes("\n".join(right)) == []
    assert prices > 1000 and len(clashes("\n".join(wrong))) == prices


def test_sales_are_compared_when_the_file_holds_only_names(tmp_path, monkeypatch) -> None:
    """Since ADR-0050 the pipeline may open a names file: no sales row, and a schema of the warehouse. The
    check must read the numbers from there. Read from the file it would find no sale and never speak."""
    pytest.importorskip("sqlglot")
    from agentic_reporting.data import warehouse
    from agentic_reporting.data.postgres_sql import to_postgres
    names, asked = names_file(tmp_path), []

    def read_rows(sql: str, target: warehouse.Target) -> list:
        asked.append(to_postgres(sql, target))                   # refuses what it cannot translate
        with contextlib.closing(sqlite3.connect(DB)) as full:
            return full.execute(sql).fetchall()
    monkeypatch.setattr(warehouse, "read_rows", read_rows)
    chunk = Chunk(id="doc:x:p1:t0", source="doc", title="x", text="Internet sales in France in 2012 were $5.")
    assert [c.stated for c in clash.find_clashes([chunk], load(names))] == ["5"]
    assert load(names).prices == load(DB).prices and all('"sales_v1"' in sql for sql in asked)


def names_file(folder) -> Path:
    path = folder / "names.sqlite"
    shutil.copy(DB, path)
    with contextlib.closing(sqlite3.connect(path)) as names, names:
        for table in ("FactInternetSales", "FactResellerSales"):
            names.execute(f"DELETE FROM {table}")
        names.execute("CREATE TABLE _published (version TEXT NOT NULL, schema TEXT NOT NULL)")
        names.execute("INSERT INTO _published VALUES ('v1', 'sales_v1')")
    return path
