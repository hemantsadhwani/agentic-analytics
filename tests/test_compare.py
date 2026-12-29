"""Two periods in one question: the time rules and the pure comparison parts. No database.

``timeframe.resolve_two`` reads the two periods; ``compare`` swaps the dates, strips a LIMIT,
aligns the rows and does the subtraction (ADR-0015).
"""

from __future__ import annotations

from datetime import date

import pytest

from agentic_reporting.agents.sales_chat.compare import (
    CannotCompare,
    ComparedMetric,
    Table,
    change,
    combine,
    signed,
    strip_limit,
    swap_dates,
)
from agentic_reporting.agents.sales_chat.timeframe import resolve, resolve_two, shift_back

ANCHOR = date(2013, 11, 29)          # AdventureWorks sales: complete through this day


# --- the rules ----------------------------------------------------------------------------

@pytest.mark.parametrize("q, relation, first, second", [
    # same period a year earlier
    ("profit this quarter vs last year", "year_earlier",
     ("2013-10-01", "2013-11-29"), ("2012-10-01", "2012-11-29")),
    ("profit this quarter versus last year", "year_earlier",
     ("2013-10-01", "2013-11-29"), ("2012-10-01", "2012-11-29")),
    ("profit this quarter compared with the same period last year", "year_earlier",
     ("2013-10-01", "2013-11-29"), ("2012-10-01", "2012-11-29")),
    ("units in Q3 2013 compared to the same quarter last year", "year_earlier",
     ("2013-07-01", "2013-09-30"), ("2012-07-01", "2012-09-30")),
    ("sales in q3 2013 against last year", "year_earlier",
     ("2013-07-01", "2013-09-30"), ("2012-07-01", "2012-09-30")),
    ("sales in q3 2013 year on year", "year_earlier",
     ("2013-07-01", "2013-09-30"), ("2012-07-01", "2012-09-30")),
    ("sales in q3 2013 year-over-year", "year_earlier",
     ("2013-07-01", "2013-09-30"), ("2012-07-01", "2012-09-30")),
    ("sales in march 2013 yoy", "year_earlier",
     ("2013-03-01", "2013-03-31"), ("2012-03-01", "2012-03-31")),
    ("sales this month compared with a year ago", "year_earlier",
     ("2013-11-01", "2013-11-29"), ("2012-11-01", "2012-11-29")),
    ("profit this quarter and the same quarter last year", "year_earlier",
     ("2013-10-01", "2013-11-29"), ("2012-10-01", "2012-11-29")),
    ("sales this month and a year earlier", "year_earlier",
     ("2013-11-01", "2013-11-29"), ("2012-11-01", "2012-11-29")),
    ("sales in q3 2013 vs q3 2012", "year_earlier",              # two phrases, a year apart
     ("2013-07-01", "2013-09-30"), ("2012-07-01", "2012-09-30")),
    ("sales in 2013 and last year", "year_earlier",              # both readings are 2012
     ("2013-01-01", "2013-12-31"), ("2012-01-01", "2012-12-31")),
    # the preceding period
    ("units this month vs the previous month", "previous_period",
     ("2013-11-01", "2013-11-29"), ("2013-10-01", "2013-10-29")),
    ("units this quarter compared with the prior quarter", "previous_period",
     ("2013-10-01", "2013-11-29"), ("2013-07-01", "2013-08-29")),
    ("units in q4 2013 quarter on quarter", "previous_period",
     ("2013-10-01", "2013-12-31"), ("2013-07-01", "2013-09-30")),
    ("units in march 2013 month over month", "previous_period",
     ("2013-03-01", "2013-03-31"), ("2013-02-01", "2013-02-28")),
    # two separate periods: no change is computed
    ("profit this quarter and 2012", "separate",
     ("2013-10-01", "2013-11-29"), ("2012-01-01", "2012-12-31")),
    ("sales in january 2013 and march 2013", "separate",       # the later period first
     ("2013-03-01", "2013-03-31"), ("2013-01-01", "2013-01-31")),
    ("sales in q3 2012 vs q3 2013", "year_earlier",            # so this is year on year too
     ("2013-07-01", "2013-09-30"), ("2012-07-01", "2012-09-30")),
    # "and last year" without a vs-word: same dates, or the whole year? Ask.
    ("profit this quarter and last year", "ambiguous",
     ("2013-10-01", "2013-11-29"), ("2012-10-01", "2012-11-29")),
    ("profit this quarter and the last year", "ambiguous",
     ("2013-10-01", "2013-11-29"), ("2012-10-01", "2012-11-29")),
])
def test_two_period_rules(q: str, relation: str, first: tuple[str, str],
                          second: tuple[str, str]) -> None:
    t = resolve_two(q, ANCHOR)
    assert t is not None and t.relation == relation
    assert (t.primary.start, t.primary.end) == first
    assert (t.second.start, t.second.end) == second


def test_the_ambiguous_reading_carries_the_whole_year() -> None:
    t = resolve_two("profit this quarter and last year", ANCHOR)
    assert t.whole_year and (t.whole_year.start, t.whole_year.end) == ("2012-01-01", "2012-12-31")
    assert "2012" in t.rule


@pytest.mark.parametrize("q, unit_start", [
    ("sales vs last year", "2013-01-01"),          # no period named: year to date
    ("sales month on month", "2013-11-01"),        # month to date
    ("sales quarter over quarter", "2013-10-01"),  # quarter to date
])
def test_no_period_named_uses_the_anchor_to_date(q: str, unit_start: str) -> None:
    t = resolve_two(q, ANCHOR)
    assert (t.primary.start, t.primary.end) == (unit_start, "2013-11-29")
    assert t.primary.phrase == ""


@pytest.mark.parametrize("q", [
    "sales in 2012 and 2013",                     # one range of whole years, as before
    "sales in France and Germany in 2013",        # "and" between two places
    "sales this quarter and this year",           # overlapping: not two separate periods
    "internet sales last month",
    "top 5 products by sales in 2013",
])
def test_one_period_questions_are_not_comparisons(q: str) -> None:
    assert resolve_two(q, ANCHOR) is None


def test_single_range_resolve_is_unchanged() -> None:
    tr = resolve("in 2012 and 2013", ANCHOR)
    assert (tr.start, tr.end) == ("2012-01-01", "2013-12-31")
    tr = resolve("this quarter vs last year", ANCHOR)       # the first phrase, as always
    assert (tr.start, tr.end) == ("2013-10-01", "2013-11-29")


def test_moving_a_date_back_clamps_the_day() -> None:
    assert shift_back(date(2012, 2, 29), 12) == date(2011, 2, 28)          # leap day
    assert shift_back(date(2013, 3, 31), 1) == date(2013, 2, 28)
    assert shift_back(date(2013, 11, 29), 1) == date(2013, 10, 29)
    assert shift_back(date(2012, 2, 29), 1, keep_month_end=True) == date(2012, 1, 31)
    assert shift_back(date(2013, 1, 15), 3) == date(2012, 10, 15)          # across a year


def test_a_leap_february_a_year_earlier() -> None:
    t = resolve_two("sales in february 2012 yoy", ANCHOR)
    assert (t.second.start, t.second.end) == ("2011-02-01", "2011-02-28")


# --- the date swap ------------------------------------------------------------------------

SQL = ("SELECT SUM(x) AS total_sales FROM FactSales WHERE FactSales.OrderDate "
       "BETWEEN '2013-10-01' AND '2013-11-29'")


def test_swap_replaces_both_dates() -> None:
    out = swap_dates(SQL, ("2013-10-01", "2013-11-29"), ("2012-10-01", "2012-11-29"))
    assert "'2012-10-01' AND '2012-11-29'" in out and "2013" not in out


def test_one_replacement_cannot_feed_the_other() -> None:
    # Old end = new start. Two plain str.replace calls would turn A→B, then every B→C.
    sql = "SELECT 1 FROM t WHERE d BETWEEN '2013-01-01' AND '2013-02-01'"
    out = swap_dates(sql, ("2013-01-01", "2013-02-01"), ("2013-02-01", "2013-03-01"))
    assert out.endswith("BETWEEN '2013-02-01' AND '2013-03-01'")


def test_a_date_literal_that_would_not_move_is_refused() -> None:
    with pytest.raises(CannotCompare, match="2013-11"):
        swap_dates(SQL + " AND substr(OrderDate, 1, 7) = '2013-11'",
                   ("2013-10-01", "2013-11-29"), ("2012-10-01", "2012-11-29"))


@pytest.mark.parametrize("sql, out", [
    ("SELECT a FROM t ORDER BY 2 DESC LIMIT 5", "SELECT a FROM t ORDER BY 2 DESC"),
    ("SELECT a FROM t ORDER BY 2 DESC limit 5 offset 10", "SELECT a FROM t ORDER BY 2 DESC"),
    ("SELECT a FROM (SELECT a FROM t LIMIT 5) GROUP BY 1",       # inside: not top-level
     "SELECT a FROM (SELECT a FROM t LIMIT 5) GROUP BY 1"),
    ("SELECT a FROM t", "SELECT a FROM t"),
])
def test_strip_limit(sql: str, out: str) -> None:
    assert strip_limit(sql) == out


# --- align and subtract -------------------------------------------------------------------

def test_one_total_row() -> None:
    cols, rows = combine(Table(["total_sales"], [[150.0]]),
                         Table(["total_sales"], [[100.0]]),
                         ComparedMetric("total_sales", "year_earlier", "usd"))
    assert cols == ["total_sales", "total_sales_earlier", "change", "change_pct"]
    assert rows == [[150.0, 100.0, 50.0, 50.0]]


def test_rows_align_by_label_in_the_first_results_order() -> None:
    cols, rows = combine(Table(["region", "total_sales"], [["West", 10.0], ["East", 20.0], ["New", 5.0]]),
                         Table(["region", "total_sales"], [["East", 40.0], ["West", 5.0]]),
                         ComparedMetric("total_sales", "previous_period", "usd"))
    assert cols == ["region", "total_sales", "total_sales_earlier", "change", "change_pct"]
    assert rows == [["West", 10.0, 5.0, 5.0, 100.0], ["East", 20.0, 40.0, -20.0, -50.0],
                    ["New", 5.0, None, None, None]]


def test_the_value_column_is_found_by_the_metric_name() -> None:
    cols, rows = combine(Table(["region", "total_sales", "units"], [["West", 10.0, 3]]),
                         Table(["region", "total_sales", "units"], [["West", 4.0, 1]]),
                         ComparedMetric("total_sales", "year_earlier", "usd"))
    assert rows == [["West", 10.0, 4.0, 6.0, 150.0]]


def test_a_month_by_month_list_is_refused() -> None:
    with pytest.raises(CannotCompare, match="month-by-month"):
        combine(Table(["month", "total_sales"], [["2013-10", 1.0], ["2013-11", 2.0]]),
                Table(["month", "total_sales"], [["2012-10", 1.0], ["2012-11", 2.0]]),
                ComparedMetric("total_sales", "year_earlier", "usd"))


# --- a period label is not a label for alignment (found 5 Dec 2026, real-model run) -----------

def test_a_month_label_on_one_row_each_is_compared() -> None:
    """The exact case from a Gemma 3 12B run of ``eval/chat_eval.py``: "How many units of Road
    Bikes were sold this month compared with the previous month?" The SQL labelled its row with
    ``strftime('%Y-%m', OrderDate) AS month``. "2013-11" never meets "2013-10", so the answer
    said "no data" for October, which was false. The month column is now left out."""
    cols, rows = combine(Table(["month", "total_units"], [["2013-11", 1450]]),
                         Table(["month", "total_units"], [["2013-10", 1300]]),
                         ComparedMetric("total_units", "previous_period", "count"))
    assert cols == ["total_units", "total_units_earlier", "change", "change_pct"]
    assert rows == [[1450, 1300, 150, 11.5]]


@pytest.mark.parametrize("now, before", [
    ("2013", "2012"), ("2013-11-29", "2012-11-29"), ("2013-Q4", "2012-Q4"), ("Q4 2013", "Q4 2012"),
])
def test_every_documented_period_shape_is_left_out(now: str, before: str) -> None:
    cols, rows = combine(Table(["period", "total_sales"], [[now, 150.0]]),
                         Table(["period", "total_sales"], [[before, 100.0]]),
                         ComparedMetric("total_sales", "year_earlier", "usd"))
    assert cols[0] == "total_sales" and rows == [[150.0, 100.0, 50.0, 50.0]]


def test_a_month_by_month_list_inside_a_quarter_is_still_refused() -> None:
    """Three months each: without the month column the rows cannot be told apart."""
    with pytest.raises(CannotCompare, match="month-by-month"):
        combine(Table(["month", "total_sales"], [["2013-10", 1.0], ["2013-11", 2.0], ["2013-12", 3.0]]),
                Table(["month", "total_sales"], [["2013-07", 1.0], ["2013-08", 2.0], ["2013-09", 3.0]]),
                ComparedMetric("total_sales", "previous_period", "usd"))
    with pytest.raises(CannotCompare, match="month-by-month"):     # by territory and by month
        combine(Table(["territory", "month", "total_sales"],
                      [["France", "2013-10", 1.0], ["France", "2013-11", 2.0]]),
                Table(["territory", "month", "total_sales"],
                      [["France", "2012-10", 1.0], ["France", "2012-11", 2.0]]),
                ComparedMetric("total_sales", "year_earlier", "usd"))


def test_a_product_breakdown_is_unchanged() -> None:
    cols, rows = combine(Table(["product", "total_units"], [["Road-150", 10], ["Road-250", 4]]),
                         Table(["product", "total_units"], [["Road-250", 2], ["Road-150", 5]]),
                         ComparedMetric("total_units", "year_earlier", "count"))
    assert cols == ["product", "total_units", "total_units_earlier", "change", "change_pct"]
    assert rows == [["Road-150", 10, 5, 5, 100.0], ["Road-250", 4, 2, 2, 100.0]]


def test_territory_and_month_labels_align_by_territory() -> None:
    cols, rows = combine(Table(["territory", "month", "total_sales"],
                               [["France", "2013-11", 30.0], ["Germany", "2013-11", 20.0]]),
                         Table(["territory", "month", "total_sales"],
                               [["Germany", "2013-10", 10.0], ["France", "2013-10", 40.0]]),
                         ComparedMetric("total_sales", "previous_period", "usd"))
    assert cols == ["territory", "total_sales", "total_sales_earlier", "change", "change_pct"]
    assert rows == [["France", 30.0, 40.0, -10.0, -25.0], ["Germany", 20.0, 10.0, 10.0, 100.0]]


def test_a_column_where_only_some_values_look_like_periods_stays_a_label() -> None:
    """A model called "2013" next to "Road-150" is a name, not a period: keep it, align by it."""
    cols, rows = combine(Table(["model", "total_units"], [["2013", 7], ["Road-150", 10]]),
                         Table(["model", "total_units"], [["Road-150", 5], ["2013", 7]]),
                         ComparedMetric("total_units", "year_earlier", "count"))
    assert cols[0] == "model"
    assert rows == [["2013", 7, 7, 0, 0.0], ["Road-150", 10, 5, 5, 100.0]]


def test_a_year_held_as_a_number_stays_a_number_column() -> None:
    """``CalendarYear`` as an integer is a number column, not a label: nothing about it changed.
    The metric is found by its name, so the year is never taken for the value either."""
    cols, rows = combine(Table(["CalendarYear", "total_sales"], [[2013, 150.0]]),
                         Table(["CalendarYear", "total_sales"], [[2012, 100.0]]),
                         ComparedMetric("total_sales", "year_earlier", "usd"))
    assert cols == ["total_sales", "total_sales_earlier", "change", "change_pct"]
    assert rows == [[150.0, 100.0, 50.0, 50.0]]


def test_separate_periods_get_no_change_columns() -> None:
    cols, rows = combine(Table(["total_sales"], [[3.0]]),
                         Table(["total_sales"], [[9.0]]),
                         ComparedMetric("total_sales", "separate", "usd"))
    assert cols == ["total_sales", "total_sales_earlier"] and rows == [[3.0, 9.0]]


def test_a_percent_metric_changes_in_points() -> None:
    cols, rows = combine(Table(["gross_margin_pct"], [[25.7]]),
                         Table(["gross_margin_pct"], [[22.1]]),
                         ComparedMetric("gross_margin_pct", "year_earlier", "pct"))
    assert cols == ["gross_margin_pct", "gross_margin_pct_earlier", "change_pts"]
    assert rows == [[25.7, 22.1, 3.6]]


def test_change_maths() -> None:
    assert change(150.0, 100.0, "usd") == {"change": 50.0, "change_pct": 50.0}
    assert change(5.0, 0.0, "count") == {"change": 5.0, "change_pct": None}     # no base
    assert change(5.0, None, "usd") == {"change": None, "change_pct": None}
    assert change(1.0, 3.0, "usd") == {"change": -2.0, "change_pct": -66.7}
    assert signed("1,234.5") == "+1,234.5" and signed("-3.2") == "-3.2"


def test_swap_refuses_a_year_written_as_a_number():
    """``CalendarYear = 2013`` would stay 2013 in the second query: refuse, do not mislead."""
    from agentic_reporting.agents.sales_chat.compare import CannotCompare, swap_dates
    sql = ("SELECT SUM(x) FROM f JOIN DimDate d ON d.DateKey = f.OrderDateKey "
           "WHERE f.OrderDate BETWEEN '2013-10-01' AND '2013-11-29' AND d.CalendarYear = 2013")
    with pytest.raises(CannotCompare, match="year as a number"):
        swap_dates(sql, ("2013-10-01", "2013-11-29"), ("2012-10-01", "2012-11-29"))


def test_swap_ignores_a_year_inside_a_name_or_a_bigger_number():
    from agentic_reporting.agents.sales_chat.compare import swap_dates
    sql = ("SELECT ROUND(SUM(x), 2) FROM f WHERE p = 'Discount-2013' AND q > 20130 "
           "AND f.OrderDate BETWEEN '2013-10-01' AND '2013-11-29'")
    out = swap_dates(sql, ("2013-10-01", "2013-11-29"), ("2012-10-01", "2012-11-29"))
    assert "'2012-10-01' AND '2012-11-29'" in out and "'Discount-2013'" in out


def test_a_label_only_the_earlier_period_has_is_kept_when_asked() -> None:
    """ADR-0034, defect d: Wheels sold last year and not this year. Left out, the rows no
    longer add up to last year's total and the fall is hidden."""
    args = (Table(["subcategory", "total_sales"], [["Road Bikes", 30.0], ["Helmets", 5.0]]),
            Table(["subcategory", "total_sales"], [["Wheels", 9.0], ["Road Bikes", 20.0]]),
            ComparedMetric("total_sales", "year_earlier", "usd"))
    cols, rows = combine(*args, earlier_only=True)
    assert cols == ["subcategory", "total_sales", "total_sales_earlier", "change", "change_pct"]
    assert rows == [["Road Bikes", 30.0, 20.0, 10.0, 50.0], ["Helmets", 5.0, None, None, None],
                    ["Wheels", None, 9.0, None, None]]
    assert sum(r[2] or 0 for r in rows) == 29.0              # the earlier total is whole again
    assert combine(*args)[1] == rows[:2]                     # off by default: a top-N question


def test_a_total_has_no_labels_to_keep() -> None:
    cols, rows = combine(Table(["total_sales"], [[150.0]]),
                         Table(["total_sales"], [[100.0]]),
                         ComparedMetric("total_sales", "year_earlier", "usd"), earlier_only=True)
    assert rows == [[150.0, 100.0, 50.0, 50.0]]
