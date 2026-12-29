"""The investigation gate (agents/investigation/gate.py): code only. Which questions are investigated,
what scope they get, and which are answered with a question or a refusal instead."""

from __future__ import annotations

import pytest
from investigate_helpers import AW, DEC, JUNE, Q1

from agentic_reporting.agents.investigation import gate

pytestmark = pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite")


def decide(q: str, metric: str | None = None) -> gate.Gate:
    from agentic_reporting.agents.sales_chat.chat import _time_words, _without_spans, knowledge
    from agentic_reporting.data.schema_graph import link
    g, idx = knowledge(AW)
    m = idx.match(q)
    rest = _without_spans(q, [(x.start, x.end) for x in m])
    lr = link(q, g, metric=metric, filter_columns=[x.column for x in m],
              explained_words=idx.explained(m) | _time_words(rest))
    return gate.decide(q, AW, gate.Reading(g, idx, lr), metric=metric)


@pytest.mark.parametrize(("q", "metric", "a", "b"), [
    (DEC, "total_sales", "2013-11-01", "2013-12-01"),
    (Q1, "reseller_sales", "2012-10-01", "2013-01-01"),
    (JUNE, "total_units", "2013-05-01", "2013-06-01"),
    ("What drove internet sales of Bikes in Q3 2013?", "internet_sales", "2013-04-01", "2013-07-01"),
    ("How come total sales dropped between Q2 and Q3 2013?", "total_sales", "2013-04-01",
     "2013-07-01"),
])
def test_yes_with_the_scope_resolved_by_code(q: str, metric: str, a: str, b: str) -> None:
    g = decide(q)
    assert g.kind == "investigate", g.reason
    assert g.scope.metric == metric
    assert (g.periods.a.start, g.periods.b.start) == (a, b)


def test_names_become_filters() -> None:
    g = decide("What drove internet sales of Bikes in Q3 2013?")
    assert [(f.column, f.values) for f in g.scope.filters] == [
        ("DimProductCategory.EnglishProductCategoryName", ["Bikes"])]


@pytest.mark.parametrize("q", ["What were total sales in December 2013?",
                               "Total sales by channel in December 2013",
                               "Which product models are in the Touring Bikes subcategory?"])
def test_no_without_a_why_phrase(q: str) -> None:
    assert decide(q).kind == "no"


def test_a_forecast_why_keeps_the_forecast_route() -> None:
    assert decide("Why is the forecast for total units so low next month?").kind == "no"


def test_a_word_it_cannot_place_is_left_to_todays_not_understood() -> None:
    g = decide("Why did Atlas Laptop sales fall in June 2013?")
    assert g.kind == "no" and "atla" in g.reason


def test_target_questions_are_refused_with_the_two_period_form() -> None:
    for q in ("Why did we miss target in December 2013?",
              "Why did total sales miss the quota in Q1 2013?"):
        g = decide(q)
        assert g.kind == "ask" and g.answer.status == "refused"
        assert "no targets" in g.answer.text
        assert g.answer.options[0]["rephrase"].startswith("Why did total sales change in")


def test_no_period_asks_back_with_an_option() -> None:
    g = decide("Why did sales fall?")
    assert g.kind == "ask" and g.answer.status == "clarify"
    assert g.answer.options == [{"label": "in November 2013",
                                 "rephrase": "Why did sales fall in November 2013?"}]


def test_a_period_named_two_ways_asks_back() -> None:
    g = decide("Why did total sales fall this quarter and last year?")
    assert g.kind == "ask" and len(g.answer.options) == 2


def test_a_period_outside_the_data_is_refused() -> None:
    g = decide("Why did total sales fall in 2020?")
    assert g.kind == "ask" and g.answer.status == "refused"
    assert "2010-12-29 to 2014-01-28" in g.answer.text


def test_total_units_by_region_is_units_here_and_the_old_route_is_unchanged() -> None:
    """"total units by sales territory region" used to link to total sales (the word "sales"
    in the column's name tied with "units"); the gate read it again as units. Since ADR-0034
    (defect b) schema linking reads it as units itself, for the chat too."""
    q = "What drove the change in total units by sales territory region in June 2013?"
    g = decide(q)
    assert g.kind == "investigate" and g.scope.metric == "total_units"
    assert "sales_territory_region" in g.named_cuts
    from agentic_reporting.agents.sales_chat.chat import knowledge
    from agentic_reporting.data.schema_graph import link
    lr = link(q, knowledge(AW)[0])
    assert lr.metrics[0] == "total_units" and lr.metric_ties == []


def test_the_users_metric_choice_is_kept() -> None:
    g = decide("Why did margin fall in December 2013?", metric="gross_margin_pct")
    assert g.kind == "investigate" and g.scope.metric == "gross_margin_pct"
    assert not g.scope.additive
