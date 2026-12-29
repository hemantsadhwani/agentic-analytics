"""Investigation periods (agentic_reporting/agents/investigation/periods.py): the two periods, by code.

Most rules are checked with a fixed anchor (2013-11-29, AdventureWorks' last complete date),
so they need no database; the last test goes through ``resolve`` on AdventureWorks.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from agentic_reporting.agents.investigation.periods import resolve, resolve_at
from agentic_reporting.agents.investigation.plan import AskBack, PeriodPair

ANCHOR = date(2013, 11, 29)
AW = Path(__file__).resolve().parent.parent / "samples" / "adventureworks.sqlite"


def pair(q: str) -> PeriodPair:
    out = resolve_at(q, ANCHOR)
    assert isinstance(out, PeriodPair), out
    return out


def ends(p: PeriodPair) -> tuple[str, str, str, str]:
    return p.a.start, p.a.end, p.b.start, p.b.end


@pytest.mark.parametrize("q, want, grain", [
    ("why did sales fall in december 2013",
     ("2013-11-01", "2013-11-30", "2013-12-01", "2013-12-31"), "month"),
    ("what happened in march 2013",
     ("2013-02-01", "2013-02-28", "2013-03-01", "2013-03-31"), "month"),
    ("why did sales rise in q1 2013",
     ("2012-10-01", "2012-12-31", "2013-01-01", "2013-03-31"), "quarter"),
    ("why did sales grow in 2013",
     ("2012-01-01", "2012-12-31", "2013-01-01", "2013-12-31"), "year"),
])
def test_one_named_period_is_compared_with_the_one_before(q: str, want: tuple, grain: str
                                                          ) -> None:
    p = pair(q)
    assert ends(p) == want
    assert p.relation == "previous_period"
    assert p.a.grain == p.b.grain == grain
    assert p.a.start < p.b.start


def test_a_run_of_days_is_compared_with_as_many_days_before() -> None:
    p = pair("sales in the last 30 days")
    assert ends(p) == ("2013-10-01", "2013-10-30", "2013-10-31", "2013-11-29")


@pytest.mark.parametrize("q, want", [
    ("between q2 and q3 2013", ("2013-04-01", "2013-06-30", "2013-07-01", "2013-09-30")),
    ("why did units drop between may and june 2013",
     ("2013-05-01", "2013-05-31", "2013-06-01", "2013-06-30")),
    ("from may 2013 to june 2013", ("2013-05-01", "2013-05-31", "2013-06-01", "2013-06-30")),
    ("reseller sales q4 2012 vs q1 2013",
     ("2012-10-01", "2012-12-31", "2013-01-01", "2013-03-31")),
    # written later period first: A is still the earlier one
    ("q3 2013 and q2 2013", ("2013-04-01", "2013-06-30", "2013-07-01", "2013-09-30")),
])
def test_two_named_periods_are_those_two_earlier_first(q: str, want: tuple) -> None:
    p = pair(q)
    assert ends(p) == want
    assert p.relation == "named"
    assert "two named periods" in p.understood


def test_vs_last_year_is_the_same_dates_a_year_earlier() -> None:
    p = pair("sales in december 2013 vs last year")
    assert ends(p) == ("2012-12-01", "2012-12-31", "2013-12-01", "2013-12-31")
    assert p.relation == "year_earlier"


def test_vs_the_previous_quarter() -> None:
    p = pair("sales in q3 2013 vs the previous quarter")
    assert ends(p) == ("2013-04-01", "2013-06-30", "2013-07-01", "2013-09-30")
    assert p.relation == "previous_period"


def test_no_period_named_asks_back() -> None:
    out = resolve_at("why did sales change", ANCHOR)
    assert isinstance(out, AskBack) and out.reason == "no_period"


def test_and_last_year_is_ambiguous_and_asks_back() -> None:
    out = resolve_at("sales this quarter and last year", ANCHOR)
    assert isinstance(out, AskBack) and out.reason == "ambiguous_period"
    assert len(out.options) == 2


@pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite")
def test_resolve_on_adventureworks_anchors_on_the_data() -> None:
    p = resolve("Why did total sales fall in December 2013?", AW)
    assert isinstance(p, PeriodPair)
    assert ends(p) == ("2013-11-01", "2013-11-30", "2013-12-01", "2013-12-31")
    # "last month" is the anchor's month: the data's last complete date is 2013-11-29
    p = resolve("Why did sales change last month?", AW)
    assert isinstance(p, PeriodPair) and p.b.start == "2013-11-01" and p.b.end == "2013-11-29"
    assert isinstance(resolve("Why did sales change?", AW), AskBack)
