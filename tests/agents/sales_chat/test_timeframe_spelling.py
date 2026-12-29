"""Misspelt time words are corrected, narrowly, and the correction is shown."""

import pytest

from agentic_reporting.agents.sales_chat.timeframe import fix_spelling


@pytest.mark.parametrize(("asked", "read", "fixes"), [
    ("profit of mountain bikes between this quater and last year ?",
     "profit of mountain bikes between this quarter and last year ?", [("quater", "quarter")]),
    ("sales last yaer", "sales last year", [("yaer", "year")]),
    ("forecast for Bikes in Germany next quater",
     "forecast for Bikes in Germany next quarter", [("quater", "quarter")]),
    ("sales in the last 3 mnths", "sales in the last 3 months", [("mnths", "months")]),
    ("sales in Januray 2013", "sales in january 2013", [("Januray", "january")]),
    ("sales by wek", "sales by week", [("wek", "week")]),
])
def test_a_misspelt_time_word_is_corrected(asked, read, fixes):
    assert fix_spelling(asked) == (read, fixes)


@pytest.mark.parametrize("asked", [
    "sales this quarter",                     # already right
    "This Area Sporting Goods sales",         # a reseller's name, not a time phrase
    "Next Door Cycles sales last year",       # "Door" is not one edit from a time word
    "weak sales this month",                  # no lead-in before "weak"
    "sales for Mary",                         # a name; no year follows, so never "May"
    "sales to Marc",
    "past year sales",
    "sales in 2013",
])
def test_other_words_are_left_alone(asked):
    assert fix_spelling(asked) == (asked, [])


def test_a_word_close_to_two_time_words_is_left_alone():
    # "dayz" is one edit from "days" and from "day": two targets, so no guess
    assert fix_spelling("sales last dayz") == ("sales last dayz", [])


def test_the_writer_is_told_when_code_compares_two_periods():
    from agentic_reporting.agents.sales_chat.sql_writer import SQL_PROMPT
    from agentic_reporting.data.schema_graph import LinkResult
    assert "compare_periods" not in LinkResult("q").subset()
    assert LinkResult("q", compare_periods=True).subset()["compare_periods"] is True
    assert "compare_periods" in SQL_PROMPT.text and "GROUP BY" in SQL_PROMPT.text
