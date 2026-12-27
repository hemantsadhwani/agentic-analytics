"""The clash check (ADR-0048): a price or sales number that disagrees with our data. Code only."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from agentic_reporting.documents import Chunk, load_chunks
from agentic_reporting.ingest import clash
from agentic_reporting.ingest.our_numbers import load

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
    "The Sport-100 costs $5.",
    "Internet sales in 2012 were $9.9 million.",
    "In 2012, internet sales were $58,424,851.95, a record.",
    "Internet sales in France in 2013 were $3.2 million.",
    "Year: 2012; Internet sales: 9,842,485.20.",
    "Total sales in 2012 were $7 million.",
])
def test_a_number_that_disagrees_is_found(text: str) -> None:
    found = clashes(text)
    assert len(found) == 1 and found[0].chunk == "doc:x:p1:t0" and found[0].ours


@pytest.mark.parametrize("text", [
    # right
    "Product: Mountain-200 Black, 38; Number: BK-M68B-38; List price: 2,294.99; Dealer price: 1,376.99.",
    "Number: BK-M68B-38; List price: 2,049.10.",                             # an earlier price of ours
    "The list price of the Mountain-200 Black, 38 is $2,295.",               # rounded
    "The Sport-100 costs $34.99.",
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


def test_another_currency_anywhere_means_no_comparison() -> None:
    assert clashes("All prices in euros.", "Number: BK-M68B-38; List price: 1.00.") == []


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
