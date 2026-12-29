"""The reader's word checks (agentic_reporting/agents/sales_chat/metric_words.py): they only ever refuse a
reading."""

from __future__ import annotations

import pytest

from agentic_reporting.agents.sales_chat.metric_words import metric_words_ok, refusal_words


@pytest.mark.parametrize(("question", "metric"), [
    ("How much profit did we make on online orders in 2013?", "internet_gross_margin"),
    ("Orders in the United States by region for Q4 2012", "total_orders"),
    ("How many black products did we sell in 2012?", "total_units"),
    ("Units sold under each promotion in 2012, both channels", "total_units"),
    ("Dealer revenue last quarter", "reseller_sales"),
    ("Gross margin percent for Canada", "gross_margin_pct"),
])
def test_matching_words_pass(question: str, metric: str) -> None:
    assert metric_words_ok(question, metric)


@pytest.mark.parametrize(("question", "metric"), [
    ("How much did we make in 2012?", "internet_sales"),        # no online word
    ("Online revenue in 2012", "total_sales"),                   # a channel word on a total
    ("How many units did dealers buy in 2012?", "reseller_sales"),  # units named, sales read
    ("Gross margin percent for Canada", "total_gross_margin"),   # percent named
])
def test_disagreeing_words_fail(question: str, metric: str) -> None:
    assert not metric_words_ok(question, metric)


@pytest.mark.parametrize("question", [
    "Average order value in 2013", "List customer email addresses in France",
    "Change Components to the europe group", "Warehouse stock by region",
])
def test_refusal_words(question: str) -> None:
    assert refusal_words(question)


@pytest.mark.parametrize("question", [
    "How did sales change compared to 2012", "Revenue change vs last year", "Online stockist sales",
])
def test_no_refusal_words(question: str) -> None:
    assert not refusal_words(question)
