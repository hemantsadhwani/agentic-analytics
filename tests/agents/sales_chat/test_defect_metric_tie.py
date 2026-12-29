"""Defect b of the red-team build (ADR-0034): a metric word that is really part of a column's
name picked the metric.

"total units by sales territory region": "total ... sales" matched the metric ``total_sales``
with a gap, tied with "total units" at two words, and the metrics file's order decided:
total sales. The word "sales" there belongs to the column name "sales territory region". With
the question reader off, the answer was the wrong measure, with no warning.

Needs samples/adventureworks.sqlite; skipped without it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agentic_reporting.agents.sales_chat.chat import knowledge
from agentic_reporting.agents.sales_chat.chat.words import _TOP_N_RE, _time_words, _without_spans
from agentic_reporting.data.schema_graph import link

DB = Path(__file__).resolve().parents[3] / "samples" / "adventureworks.sqlite"
pytestmark = pytest.mark.skipif(not DB.is_file(), reason="needs samples/adventureworks.sqlite")


def read(question: str):
    g, idx = knowledge(DB)
    matches = idx.match(question)
    rest = _without_spans(question, [(m.start, m.end) for m in matches])
    explained = (idx.explained(matches) | _time_words(rest)
                 | {m.group(1) for m in _TOP_N_RE.finditer(question)})
    return link(question, g, filter_columns=[m.column for m in matches],
                explained_words=explained)


@pytest.mark.parametrize("question, metric", [
    ("total units by sales territory region in November 2013", "total_units"),
    ("total units by sales territory country in November 2013", "total_units"),
    ("total units in Germany by sales territory region in November 2013", "total_units"),
    ("units by sales territory region in 2013", "total_units"),
    ("total orders by sales territory group in 2013", "total_orders"),
    ("orders in the sales territory group Europe in 2013", "total_orders"),
    ("profit by sales territory group in 2013", "total_gross_margin"),
])
def test_a_word_inside_a_column_name_does_not_pick_the_metric(question, metric):
    lr = read(question)
    assert lr.metrics[:1] == [metric]
    assert lr.metric_ties == []          # no tie is left for file order to decide


@pytest.mark.parametrize("question, metric", [
    ("total sales by sales territory region in 2013", "total_sales"),
    ("sales by sales territory group in 2013", "total_sales"),
    ("internet sales by sales territory country in 2013", "internet_sales"),
    ("reseller sales by sales territory group in 2013", "reseller_sales"),
    ("gross margin by sales territory group in 2013", "total_gross_margin"),
    ("total units by country in November 2013", "total_units"),
])
def test_questions_that_were_right_stay_right(question, metric):
    assert read(question).metrics[:1] == [metric]


def test_a_real_tie_is_still_reported():
    """Two metric words, neither inside a column name: the tie stays for the reader."""
    lr = read("profit and sales in 2013")
    assert lr.metrics and lr.metric_ties
