"""The correction detector: "no, I meant ..." and nothing else (kept from the learning loop, ADR-0046)."""

from __future__ import annotations

import pytest
from session_helpers import AW, needs_aw

from agentic_reporting.agents.sales_chat import chat
from agentic_reporting.agents.sales_chat.corrections import corrected_to, is_correction

SALES = "metric:total_sales"
GERMANY = "value:DimSalesTerritory.SalesTerritoryRegion=Germany"
FRANCE = "value:DimSalesTerritory.SalesTerritoryRegion=France"


@pytest.mark.parametrize("message", [
    "No, I meant total gross margin", "no - total gross margin", "Wrong, show me gross margin",
    "I meant gross margin", "not that, the margin", "That's wrong", "no that is not it",
])
def test_a_person_who_corrects_is_heard(message):
    assert is_correction(message)


@pytest.mark.parametrize("message", [
    "No discount this time, what were total sales in Germany in 2012?", "What were total sales?",
    "Show November by month", "Nothing else, thanks",
])
def test_an_ordinary_message_is_no_correction(message):
    assert not is_correction(message)


def meaning(message: str, read_as: str = SALES) -> str | None:
    return corrected_to(message, read_as, *chat.knowledge(AW))


@needs_aw
def test_the_other_measure_is_named():
    assert meaning("No, I meant total gross margin in Germany in 2013") == "metric:total_gross_margin"


@needs_aw
def test_a_place_is_corrected_by_a_place_and_not_by_a_measure():
    assert meaning("No, I meant France", GERMANY) == FRANCE
    assert meaning("No, I meant total gross margin", GERMANY) is None


@needs_aw
@pytest.mark.parametrize("message", [
    "No, I meant my boss wants this", "No, that is wrong", "No, I meant 2012", "No, I meant sell-through",
    "No, I meant total sales",                                      # that is what it was read as
])
def test_a_message_that_names_no_other_measure_means_nothing(message):
    assert meaning(message) is None


@needs_aw
def test_two_other_places_are_no_answer():
    assert meaning("No, I meant France and Canada", GERMANY) is None
