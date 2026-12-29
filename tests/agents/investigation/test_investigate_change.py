"""The typed way in: a series, a month and a side go straight to the team; no question is read."""

from __future__ import annotations

import pytest
from investigate_helpers import AW, RoleFake, documents

from agentic_reporting.agents.investigation.change import Change, Explained, NothingToCompare, explain
from agentic_reporting.agents.investigation.investigator import Investigator
from agentic_reporting.core import progress

pytestmark = pytest.mark.skipif(not AW.exists(), reason="samples/adventureworks.sqlite is not here")


def told(change: Change) -> Explained:
    return explain(Investigator(AW, RoleFake(), docs=documents(RoleFake())), change)


def test_one_series_is_compared_with_the_month_before() -> None:
    found = told(Change("2013-06", "under", series="Bikes|Canada"))
    assert (found.before, found.now) == (699, 269)
    assert found.sentences[0] == \
        "Total units sold fell from 699 in May 2013 to 269 in June 2013 (-430, -61.5%)."
    assert (found.clear_part.split, found.clear_part.part) == ("channel", "Reseller")


def test_all_products_together_have_no_filter() -> None:
    assert told(Change("2013-06", "under")).now == 9662


def test_a_rise_that_stayed_under_the_forecast_has_no_clear_part() -> None:
    found = told(Change("2013-07", "under"))
    assert found.now > found.before
    assert found.clear_part is None


def test_a_source_that_stops_early_is_explained_as_a_gap() -> None:
    found = told(Change("2013-11", "stops", source="Reseller"))
    assert found.clear_part is None
    assert "reseller data" in " ".join(found.sentences).lower()


def test_a_month_without_sales_is_nothing_to_compare() -> None:
    with pytest.raises(NothingToCompare):
        told(Change("2009-06", "under"))


def test_the_specialists_report_while_they_work() -> None:
    seen: set[str] = set()
    with progress.updates(lambda kind, data: seen.add(data["agent"]) if kind == "task_started" else None):
        told(Change("2013-06", "under", series="Bikes|Canada"))
    assert {"sales", "documents"} <= seen
