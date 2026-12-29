"""Investigation cuts (agentic_reporting/agents/investigation/{dims,cuts,completeness}.py) on AdventureWorks.

The reference numbers were measured with direct SQL (spike, Dec 2026):

* total sales Nov 2013 → Dec 2013: 5,197,154.91 → 1,874,360.29 (-3,322,794.62, -63.9%);
  by channel Reseller -3,416,234.85 (102.8% of the change), Internet +93,440.23;
* total units May 2013 → June 2013: 14,973 → 9,662 (-5,311); Reseller -5,937 (111.8%),
  Internet +626;
* reseller sales Q4 2012 → Q1 2013: 7,534,275.93 → 10,542,661.42; Touring Bikes
  +2,146,857.99 (71.4%).

AdventureWorks is a download (python samples/load_adventureworks.py); CI's chat-eval job has it.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from agentic_reporting.agents.investigation import completeness, cuts, dims
from agentic_reporting.agents.investigation.plan import Period, Periods, ScopeFilter, Within

AW = Path(__file__).resolve().parent.parent / "samples" / "adventureworks.sqlite"
pytestmark = pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite")

CATEGORY = "DimProductCategory.EnglishProductCategoryName"
SUBCATEGORY = "DimProductSubcategory.EnglishProductSubcategoryName"


def month(ym: str, end: str) -> Period:
    return Period(label=ym, start=f"{ym}-01", end=f"{ym}-{end}", grain="month")


OCT, NOV, DEC = month("2013-10", "31"), month("2013-11", "30"), month("2013-12", "31")
MAY, JUN = month("2013-05", "31"), month("2013-06", "30")
Q4_2012 = Period(label="Q4 2012", start="2012-10-01", end="2012-12-31", grain="quarter")
Q1_2013 = Period(label="Q1 2013", start="2013-01-01", end="2013-03-31", grain="quarter")


def sql(q: str) -> list[tuple]:
    conn = sqlite3.connect(f"file:{AW.as_posix()}?mode=ro", uri=True)
    try:
        return conn.execute(q).fetchall()
    finally:
        conn.close()


def by_label(cut) -> dict:
    return {m.label: m for m in cut.members}


def pct(x: float | None) -> float | None:
    return None if x is None else round(100 * x, 1)


# --- the three reference stories ------------------------------------------------------------

def test_story_total_sales_december_2013_by_channel() -> None:
    s = dims.scope(AW, "total_sales")
    cut = cuts.run_cut(s, "channel", Periods(a=NOV, b=DEC), AW)
    assert cut.status == "ok"
    assert (cut.total_a, cut.total_b) == (5197154.91, 1874360.29)
    assert cut.change == pytest.approx(-3322794.62, abs=0.005)
    assert round(cut.change_pct, 1) == -63.9
    top = cut.members[0]
    assert top.label == "Reseller" and top.change == pytest.approx(-3416234.85, abs=0.005)
    assert pct(top.share) == 102.8
    internet = by_label(cut)["Internet"]
    assert internet.change == pytest.approx(93440.23, abs=0.005) and pct(internet.share) == -2.8


def test_story_units_may_to_june_2013_by_channel() -> None:
    s = dims.scope(AW, "total_units")
    cut = cuts.run_cut(s, "channel", Periods(a=MAY, b=JUN), AW)
    assert (cut.status, cut.total_a, cut.total_b, cut.change) == ("ok", 14973, 9662, -5311)
    m = by_label(cut)
    assert (cut.members[0].label, m["Reseller"].change, pct(m["Reseller"].share)) == (
        "Reseller", -5937, 111.8)
    assert m["Internet"].change == 626


def test_story_reseller_sales_q4_2012_to_q1_2013_by_subcategory() -> None:
    s = dims.scope(AW, "reseller_sales")
    cut = cuts.run_cut(s, "product_subcategory", Periods(a=Q4_2012, b=Q1_2013), AW)
    assert (cut.status, cut.total_a, cut.total_b) == ("ok", 7534275.93, 10542661.42)
    top = cut.members[0]
    assert top.label == "Touring Bikes"
    assert top.change == pytest.approx(2146857.99, abs=0.005) and pct(top.share) == 71.4


# --- SQL by code: the date range is applied, every cut really groups --------------------------

def test_each_period_is_queried_with_its_own_date_range() -> None:
    s = dims.scope(AW, "total_sales")
    cut = cuts.run_cut(s, "product_category", Periods(a=NOV, b=DEC), AW)
    assert "BETWEEN '2013-11-01' AND '2013-11-30'" in cut.sql_a
    assert "BETWEEN '2013-12-01' AND '2013-12-31'" in cut.sql_b
    nov = sql("SELECT ROUND(SUM(SalesAmount), 2) FROM FactSales "
              "WHERE OrderDate BETWEEN '2013-11-01' AND '2013-11-30'")[0][0]
    every = sql("SELECT ROUND(SUM(SalesAmount), 2) FROM FactSales")[0][0]
    assert cut.total_a == nov != every


def test_every_catalogue_cut_groups_no_silent_ungrouped_total() -> None:
    """Plain word matching turns an ungoverned grouping word into an ungrouped total (spike).
    Each cut here is compiled by code from its column: each must return more than one member
    for total sales in November 2013, or the cut silently lost its grouping."""
    s = dims.scope(AW, "total_sales")
    names = dims.allowed(s, AW)
    assert names == [d.name for d in dims.catalogue()]
    for name in names:
        cut = cuts.run_cut(s, name, Periods(a=OCT, b=NOV), AW, cuts.CutOptions(top=100))
        column = dims.by_name(name).column.split(".", 1)[1]
        assert cut.status == "ok", (name, cut.note)
        assert column in cut.sql_a and "GROUP BY 1" in cut.sql_a, name
        nov = [m for m in cut.members if m.b]
        assert len(nov) > 1, f"{name}: one member only, the grouping was lost"


def test_allowed_drops_fixed_and_unreachable_cuts() -> None:
    internet = dims.scope(AW, "internet_sales")
    assert "channel" not in dims.allowed(internet, AW)          # not reachable: one channel
    assert "product_category" in dims.allowed(internet, AW)
    bikes = dims.scope(AW, "total_sales", [ScopeFilter(column=CATEGORY, label="product category",
                                                       values=["Bikes"])])
    assert "product_category" not in dims.allowed(bikes, AW)
    mtb = dims.scope(AW, "total_sales", [ScopeFilter(column=SUBCATEGORY,
                                                     label="product subcategory",
                                                     values=["Mountain Bikes"])])
    left = dims.allowed(mtb, AW)
    assert "product_subcategory" not in left and "product_category" not in left   # roll-up
    one = dims.scope(AW, "total_sales", [ScopeFilter(column="FactSales.Channel",
                                                     label="channel", values=["Internet"])])
    assert "channel" not in dims.allowed(one, AW)
    refused = cuts.run_cut(internet, "channel", Periods(a=NOV, b=DEC), AW)
    assert refused.status == "refused" and not refused.members
    assert cuts.run_cut(internet, "no_such_cut", Periods(a=NOV, b=DEC), AW).status == "refused"


# --- the join in code -----------------------------------------------------------------------

def test_a_member_in_one_period_only_is_kept() -> None:
    s = dims.scope(AW, "total_sales")
    reseller = by_label(cuts.run_cut(s, "channel", Periods(a=NOV, b=DEC), AW))["Reseller"]
    assert reseller.b == 0 and reseller.a == 3416234.85
    components = by_label(cuts.run_cut(s, "product_category", Periods(a=NOV, b=DEC), AW))["Components"]
    assert components.a == 577852.35 and components.b == 0
    assert components.change == pytest.approx(-577852.35, abs=0.005)


def test_sum_check_catches_a_member_that_went_missing(monkeypatch) -> None:
    real = cuts.query

    def drop_one(*args):
        out = real(*args)
        column, period = args[1], args[2]
        if column and period.start == DEC.start:
            return out[0], out[1][1:], out[2]          # a doctored grouped result
        return out
    monkeypatch.setattr(cuts, "query", drop_one)
    cut = cuts.run_cut(dims.scope(AW, "total_sales"), "product_category", Periods(a=NOV, b=DEC), AW)
    assert cut.status == "inconsistent" and cut.members == [] and cut.others is None
    assert "do not add up" in cut.note


def test_others_fold_keeps_the_sum() -> None:
    s = dims.scope(AW, "total_sales")
    cut = cuts.run_cut(s, "product_model", Periods(a=NOV, b=DEC), AW, cuts.CutOptions(top=3))
    assert cut.status == "ok" and len(cut.members) == 3 and cut.others is not None
    parts = [*cut.members, cut.others]
    assert sum(m.change for m in parts) == pytest.approx(cut.change, abs=0.01)
    assert sum(m.share for m in parts) == pytest.approx(1.0, abs=1e-6)
    sizes = [abs(m.change) for m in cut.members]
    assert sizes == sorted(sizes, reverse=True)


def test_total_only_cut() -> None:
    cut = cuts.run_cut(dims.scope(AW, "total_sales"), None, Periods(a=NOV, b=DEC), AW)
    assert cut.status == "ok" and cut.members == [] and cut.dimension is None
    assert (cut.total_a, cut.total_b) == (5197154.91, 1874360.29)
    assert "GROUP BY" not in cut.sql_a


def test_drill_down_within_one_member() -> None:
    s = dims.scope(AW, "total_sales")
    cut = cuts.run_cut(s, "product_category", Periods(a=NOV, b=DEC), AW,
                       cuts.CutOptions(within=Within(dimension="channel", member="Reseller")))
    assert cut.status == "ok" and cut.within.member == "Reseller"
    assert (cut.total_a, cut.total_b) == (3416234.85, 0)
    assert "FactSales.Channel = 'Reseller'" in cut.sql_a
    assert all(m.b == 0 for m in cut.members) and len(cut.members) == 4
    assert by_label(cut)["Bikes"].a == 2716128.86


def test_empty_cut() -> None:
    p = Period(label="2015-01", start="2015-01-01", end="2015-01-31", grain="month")
    q = Period(label="2015-02", start="2015-02-01", end="2015-02-28", grain="month")
    cut = cuts.run_cut(dims.scope(AW, "total_sales"), "channel", Periods(a=p, b=q), AW)
    assert cut.status == "empty" and cut.members == []


# --- metrics whose parts do not add up -----------------------------------------------------

def test_scope_aggregation_comes_from_the_governed_definition() -> None:
    assert dims.scope(AW, "total_sales").aggregation == "sum"
    assert dims.scope(AW, "total_orders").aggregation == "distinct_count"
    assert dims.scope(AW, "reseller_orders").aggregation == "distinct_count"
    ratio = dims.scope(AW, "gross_margin_pct")
    assert ratio.aggregation == "ratio" and ratio.additive is False


def test_a_ratio_has_no_shares_and_no_sum_check() -> None:
    cut = cuts.run_cut(dims.scope(AW, "gross_margin_pct"), "product_category", Periods(a=NOV, b=DEC), AW)
    assert cut.status == "ok" and cut.others is None and cut.change_pct is None
    assert cut.members and all(m.share is None for m in cut.members)
    assert "percent" in cut.note and "shares" in cut.note
    comp = by_label(cut)["Components"]               # no reseller rows, no December value
    assert comp.a is not None and comp.b is None and comp.change is None


def test_distinct_orders_add_up_by_channel_not_by_category() -> None:
    s = dims.scope(AW, "total_orders")
    ok = cuts.run_cut(s, "channel", Periods(a=NOV, b=DEC), AW)
    assert ok.status == "ok"
    assert sum(m.change for m in ok.members) == ok.change
    bad = cuts.run_cut(s, "product_category", Periods(a=NOV, b=DEC), AW)
    assert bad.status == "inconsistent" and bad.members == []
    assert "more than one product category" in bad.note


# --- completeness ---------------------------------------------------------------------------

def test_completeness_november_to_december_2013() -> None:
    s = dims.scope(AW, "total_sales")
    c = completeness.check(s, NOV, DEC, AW)
    assert c.incomplete
    assert any("reseller data ends on 2013-11-29" in n for n in c.notes)
    assert c.complete_filter is not None
    assert (c.complete_filter.column, c.complete_filter.values) == ("FactSales.Channel",
                                                                    ["Internet"])
    lfl = cuts.like_for_like(s, None, Periods(a=NOV, b=DEC), AW, c)
    assert lfl.status == "ok"
    assert lfl.change == pytest.approx(93440.23, abs=0.005) and round(lfl.change_pct, 1) == 5.2
    assert "FactSales.Channel = 'Internet'" in lfl.sql_b
    by_cat = cuts.like_for_like(s, "product_category", Periods(a=NOV, b=DEC), AW, c)
    assert by_cat.status == "ok" and "Components" not in by_label(by_cat)


def test_no_completeness_issue_for_may_to_june_2013() -> None:
    c = completeness.check(dims.scope(AW, "total_units"), MAY, JUN, AW)
    assert (c.incomplete, c.notes, c.complete_filter) == (False, [], None)


def test_one_channel_metric_past_its_end_has_no_like_for_like() -> None:
    s = dims.scope(AW, "reseller_sales")
    c = completeness.check(s, NOV, DEC, AW)
    assert c.incomplete and c.complete_filter is None
    assert any("runs past" in n for n in c.notes)
    assert cuts.like_for_like(s, None, Periods(a=NOV, b=DEC), AW, c).status == "refused"
