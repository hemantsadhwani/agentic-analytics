"""Forecast evidence (agentic_reporting/agents/investigation/forecast_evidence.py) on the fixture store.

The fixture store (eval/fixture_store.py) is typed in: its backtest has the total and
the two categories in 2013-01, 2013-10 and 2013-11 (Bikes 2013-10 is outside its band), and
its forecasts cover 2013-12 .. 2014-02. Calls go through the forecast MCP server in process.
The scope and the actual units come from AdventureWorks.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("mcp")

from agentic_reporting.agents.investigation import completeness, cuts, dims  # noqa: E402
from agentic_reporting.agents.investigation import forecast_evidence as fe  # noqa: E402
from agentic_reporting.agents.investigation.plan import Completeness, Period, Periods, ScopeFilter  # noqa: E402
from eval.fixture_store import build_store  # noqa: E402

AW = Path(__file__).resolve().parent.parent / "samples" / "adventureworks.sqlite"
pytestmark = pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite")
CATEGORY = "DimProductCategory.EnglishProductCategoryName"


def month(ym: str, end: str) -> Period:
    return Period(label=ym, start=f"{ym}-01", end=f"{ym}-{end}", grain="month")


SEP, OCT, NOV, DEC = (month("2013-09", "30"), month("2013-10", "31"), month("2013-11", "30"),
                      month("2013-12", "31"))
MAY, JUN = month("2013-05", "31"), month("2013-06", "30")


@pytest.fixture(scope="module")
def store(tmp_path_factory) -> str:
    return str(build_store(tmp_path_factory.mktemp("fc") / "forecast_store.sqlite"))


def flt(column: str, label: str, value: str) -> ScopeFilter:
    return ScopeFilter(column=column, label=label, values=[value])


def test_inside_the_band_from_the_backtest(store: str) -> None:
    s = dims.scope(AW, "total_units")
    ev = fe.expected(s, Periods(a=OCT, b=NOV), AW, store,
                     fe.EvidenceOptions(completeness.check(s, OCT, NOV, AW)))
    assert ev.status == "inside" and ev.series == "total" and ev.tool == "forecast_vs_actual"
    assert ev.arguments == {"level": "total", "from_period": "2013-11", "to_period": "2013-11"}
    assert [(r.period, r.p50, r.actual) for r in ev.rows] == [("2013-11", 1540, 1547)]
    assert "Forecasts are in units" not in ev.note          # the question is already in units


def test_outside_the_band_from_the_backtest(store: str) -> None:
    s = dims.scope(AW, "total_units", [flt(CATEGORY, "product category", "Bikes")])
    ev = fe.expected(s, Periods(a=SEP, b=OCT), AW, store)
    assert ev.status == "outside" and ev.series == "Bikes"
    assert ev.arguments["category"] == "Bikes" and ev.arguments["level"] == "category"
    assert [(r.period, r.actual) for r in ev.rows] == [("2013-10", 586)]
    assert "2013-10" in ev.note


def test_a_sales_question_gets_unit_evidence_and_says_so(store: str) -> None:
    s = dims.scope(AW, "total_sales")
    ev = fe.expected(s, Periods(a=OCT, b=NOV), AW, store)
    assert ev.status == "inside"
    assert ev.note.startswith("Forecasts are in units, not Total sales (USD)")


def test_not_comparable_when_a_source_stops_inside_the_period(store: str) -> None:
    s = dims.scope(AW, "total_sales")
    comp = completeness.check(s, NOV, DEC, AW)
    from agentic_reporting.agents.investigation.graph import gaps
    ev = fe.expected(s, Periods(a=NOV, b=DEC), AW, store, fe.EvidenceOptions(
        comp, gaps=gaps(s, type("PP", (), {"a": NOV, "b": DEC})(), AW)))
    assert ev.status == "not_comparable" and ev.tool == "get_forecast"
    assert [(r.period, r.p10, r.p50, r.p90) for r in ev.rows] == [("2013-12", 1340, 1510, 1690)]
    assert ev.note == ("Forecasts are in units, not Total sales (USD), and the actual cannot be "
                       "compared with the forecast: reseller data stops on 29 November 2013, "
                       "inside the compared periods.")
    # without the gaps: still one plain sentence, never the raw completeness notes
    bare = fe.expected(s, Periods(a=NOV, b=DEC), AW, store, fe.EvidenceOptions(comp))
    assert bare.note.endswith("a source's data stops, inside the compared periods.")
    assert "runs past" not in bare.note


def test_horizon_band_against_warehouse_units_when_complete(store: str) -> None:
    """The forecast-horizon branch with completeness said to be fine: the actual is the
    warehouse's units for the month, read by a governed compiled query."""
    s = dims.scope(AW, "total_units", [flt(CATEGORY, "product category", "Accessories")])
    ev = fe.expected(s, Periods(a=NOV, b=DEC), AW, store,
                     fe.EvidenceOptions(Completeness()))
    actual = cuts.value(s, DEC, AW)
    assert ev.tool == "get_forecast" and ev.rows[0].actual == actual
    assert ev.status == ("inside" if 820 <= actual <= 1070 else "outside")


@pytest.mark.parametrize("metric, filters, words", [
    ("reseller_sales", [], "one channel"),
    ("total_units", [flt("DimSalesTerritory.SalesTerritoryGroup", "sales territory group",
                         "Europe")], "sales territory group"),
    ("total_units", [flt("DimSalesTerritory.SalesTerritoryRegion", "sales territory region",
                         "Northwest")], "without a category"),
    ("total_units", [], "no backtest record and no forecast"),      # May → June: none in store
])
def test_no_record(store: str, metric: str, filters: list, words: str) -> None:
    s = dims.scope(AW, metric, filters)
    ev = fe.expected(s, Periods(a=MAY, b=JUN), AW, store,
                     fe.EvidenceOptions(Completeness()))
    assert ev.status == "no_record" and words in ev.note


def test_no_store_is_no_record() -> None:
    ev = fe.expected(dims.scope(AW, "total_units"), Periods(a=OCT, b=NOV), AW, None)
    assert ev.status == "no_record" and "no forecast store" in ev.note


def test_category_and_region_map_to_the_bottom_series() -> None:
    s = dims.scope(AW, "total_units", [
        flt(CATEGORY, "product category", "Bikes"),
        flt("DimSalesTerritory.SalesTerritoryRegion", "sales territory region", "Canada")])
    args, sid, _ = fe.series_for(s, "FactSales")
    assert sid == "Bikes|Canada"
    assert args == {"level": "category_territory", "category": "Bikes", "territory": "Canada"}


def test_tool_arguments_are_checked_before_any_call(store: str) -> None:
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        fe._call("forecast_vs_actual", {"level": "total", "from_period": "2013-6"}, store)
    with pytest.raises(ValidationError):
        fe._call("get_forecast", {"level": "total", "series": "Bikes"}, store)
