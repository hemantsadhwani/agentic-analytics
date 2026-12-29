"""The five forecast tools as pure functions, against the literal fixture store.

One golden table per tool, then every refusal path. The expected rows are typed in; the
numbers they come from are in ``tests/forecast_fixtures.py``.
"""

from __future__ import annotations

from contextlib import closing

import pytest
from forecast_fixtures import EXPLANATIONS, FORECASTS, RUN, build_store
from forecast_fixtures import rows as fixture_rows
from warehouse_helpers import empty_warehouse

from agentic_reporting.data.warehouse_write import Readers
from forecasting import contracts, store, tools
from forecasting.contracts import (
    BacktestReportIn,
    ExplainForecastIn,
    ForecastVsActualIn,
    GetForecastIn,
    ListSeriesIn,
)
from forecasting.warehouse_store import publish


@pytest.fixture(scope="module", params=["file", "warehouse"])
def conn(request, tmp_path_factory):
    """Every test runs twice: on the store file, and on the same run in the warehouse (ADR-0050)."""
    path = build_store(tmp_path_factory.mktemp("forecast") / "store.sqlite")
    if request.param == "file":
        with closing(store.open_ro(path)) as connection:
            yield connection
        return
    with empty_warehouse() as url:
        publish(path, RUN["run_id"], url, Readers())
        with closing(store.open_ro(path)) as connection:
            yield connection


def rows_of(result, column):
    i = result.columns.index(column)
    return [r[i] for r in result.rows]


# ------------------------------------------------------------------ the fixture itself
def test_fixture_adds_up():
    for i in range(3):
        p50 = {sid: triples[i][1] for sid, triples in FORECASTS.items()}
        assert p50["Accessories"] == p50["Accessories|Canada"] + p50["Accessories|Northwest"]
        assert p50["Bikes"] == p50["Bikes|Canada"] + p50["Bikes|Northwest"]
        assert p50["total"] == p50["Accessories"] + p50["Bikes"]
    for sid, triples in FORECASTS.items():
        for (p10, p50, p90), drivers in zip(triples, EXPLANATIONS[sid], strict=True):
            assert p10 <= p50 <= p90
            assert sum(drivers) == p50, sid


def test_fixture_series_follow_the_pipeline_rules():
    tables = fixture_rows()
    for s in tables["series"]:
        months = sorted(a["period"] for a in tables["actuals"] if a["series_id"] == s["series_id"])
        assert s["history_months"] == len(months)
        assert (s["first_month"], s["last_month"]) == (months[0], months[-1])
        assert s["status"] == ("ok" if len(months) >= contracts.MIN_HISTORY else "too_short")


def test_tool_table_matches_contract():
    assert tuple(tools.TOOL_FUNCTIONS) == contracts.TOOLS


# ------------------------------------------------------------------ golden tables
def test_list_series_golden(conn):
    res = tools.list_series(conn, ListSeriesIn())
    assert res.status == "ok"
    assert res.columns == contracts.COLUMNS["list_series"]
    assert res.rows == [
        ["total", "total", None, None, 25, "ok"],
        ["Accessories", "category", "Accessories", None, 25, "ok"],
        ["Bikes", "category", "Bikes", None, 25, "ok"],
        ["Accessories|Canada", "category_territory", "Accessories", "Canada", 10, "too_short"],
        ["Accessories|Northwest", "category_territory", "Accessories", "Northwest", 25, "ok"],
        ["Bikes|Canada", "category_territory", "Bikes", "Canada", 25, "ok"],
        ["Bikes|Northwest", "category_territory", "Bikes", "Northwest", 25, "ok"],
    ]
    assert res.meta.run_id == "fixture-run-001" and res.meta.as_of == "2013-11"
    assert res.meta.source == "forecast_store" and res.meta.unit == "units"


def test_list_series_one_level(conn):
    res = tools.list_series(conn, ListSeriesIn(level="category"))
    assert rows_of(res, "series_id") == ["Accessories", "Bikes"]


def test_get_forecast_golden(conn):
    res = tools.get_forecast(conn, GetForecastIn(level="category", horizon_months=3))
    assert res.status == "ok"
    assert res.columns == contracts.COLUMNS["get_forecast"]
    assert res.rows == [
        ["Accessories", "Accessories", None, "2013-12", 820, 940, 1070, 800, 17.5],
        ["Accessories", "Accessories", None, "2014-01", 775, 892, 1015, 0, None],     # last year 0
        ["Accessories", "Accessories", None, "2014-02", 800, 924, 1055, 855, 8.1],
        ["Bikes", "Bikes", None, "2013-12", 490, 570, 655, 525, 8.6],
        ["Bikes", "Bikes", None, "2014-01", 465, 540, 620, 490, 10.2],
        ["Bikes", "Bikes", None, "2014-02", 508, 590, 676, 542, 8.9],
    ]
    assert res.meta.note is None


def test_forecast_vs_actual_golden(conn):
    res = tools.forecast_vs_actual(conn, ForecastVsActualIn(level="category"))
    assert res.status == "ok"
    assert res.columns == contracts.COLUMNS["forecast_vs_actual"]
    assert res.rows == [
        ["Accessories", "2013-01", 790, 0, 790, None, "no"],     # actual 0: no percent error
        ["Accessories", "2013-10", 935, 943, -8, 0.8, "yes"],
        ["Accessories", "2013-11", 940, 954, -14, 1.5, "yes"],
        ["Bikes", "2013-01", 520, 490, 30, 6.1, "yes"],
        ["Bikes", "2013-10", 640, 586, 54, 9.2, "no"],           # 586 is below p10 = 600
        ["Bikes", "2013-11", 600, 593, 7, 1.2, "yes"],           # the step-2 row is not here
    ]
    assert res.meta.source == "backtest"


def test_explain_forecast_golden(conn):
    res = tools.explain_forecast(conn, ExplainForecastIn(series_id="Bikes", period="2014-01"))
    assert res.status == "ok"
    assert res.columns == contracts.COLUMNS["explain_forecast"]
    assert res.rows == [["recent_level", 593, "up"], ["seasonality", -81, "down"], ["trend", 28, "up"]]
    assert sum(rows_of(res, "contribution_units")) == 540
    assert "540" in res.meta.note


def test_backtest_report_golden(conn):
    res = tools.backtest_report(conn, BacktestReportIn())
    assert res.status == "ok"
    assert res.columns == contracts.COLUMNS["backtest_report"]
    assert res.rows == [
        ["lightgbm_global", "total", 1, 6, 8.1, 0.72, -1.2, 83.3, 21.4, "yes"],
        ["lightgbm_global", "category", 2, 6, 10.4, 0.81, -2.1, 79.2, 18.7, "yes"],
        ["lightgbm_global", "category_territory", 3, 6, 14.6, 0.88, -3.4, 77.8, 15.2, "yes"],
        ["ets", "total", 1, 6, 9.3, 0.8, 1.8, 75.0, 9.7, "no"],
        ["ets", "category", 2, 6, 11.9, 0.91, 2.5, 75.0, 7.1, "no"],
        ["ets", "category_territory", 3, 6, 16.1, 0.97, 3.1, 72.2, 6.4, "no"],
        ["seasonal_naive", "total", 1, 6, 10.3, 1.0, 4.4, 66.7, 0.0, "no"],
        ["seasonal_naive", "category", 2, 6, 12.8, 1.0, 5.2, 66.7, 0.0, "no"],
        ["seasonal_naive", "category_territory", 3, 6, 17.2, 1.0, 6.1, 63.9, 0.0, "no"],
    ]


def test_backtest_report_filters(conn):
    res = tools.backtest_report(conn, BacktestReportIn(model_name="ets", level="category"))
    assert res.rows == [["ets", "category", 2, 6, 11.9, 0.91, 2.5, 75.0, 7.1, "no"]]


# ------------------------------------------------------------------ get_forecast: refusals
@pytest.mark.parametrize("args, status", [
    ({"level": "category", "category": "Helmets"}, "unknown_series"),               # not in the store
    ({"level": "category", "category": "Bikes", "territory": "Canada"}, "unknown_series"),
    ({"level": "category", "territory": "Canada"}, "unknown_series"),
    ({"level": "total", "category": "Bikes"}, "unknown_series"),
    ({"level": "category_territory", "category": "Bikes", "territory": "Mars"}, "unknown_series"),
    ({"level": "category", "horizon_months": 4}, "out_of_horizon"),
    ({"level": "category", "as_of": "2013-12"}, "stale"),
    ({"level": "category_territory", "category": "Accessories", "territory": "Canada"}, "too_short"),
])
def test_get_forecast_refusals(conn, args, status):
    res = tools.get_forecast(conn, GetForecastIn(**args))
    assert res.status == status
    assert res.rows == []
    assert res.columns == contracts.COLUMNS["get_forecast"]


def test_get_forecast_as_of_same_month_is_fine(conn):
    assert tools.get_forecast(conn, GetForecastIn(level="total", as_of="2013-11")).status == "ok"


def test_too_short_single_names_the_series(conn):
    res = tools.get_forecast(conn, GetForecastIn(level="category_territory", category="Accessories",
                                                 territory="Canada"))
    assert "Accessories|Canada" in res.meta.note


def test_too_short_left_out_of_a_many_series_answer(conn):
    res = tools.get_forecast(conn, GetForecastIn(level="category_territory", category="Accessories"))
    assert res.status == "ok"
    assert set(rows_of(res, "series_id")) == {"Accessories|Northwest"}
    assert res.meta.note == "Left out (too_short: under 24 months of history): Accessories|Canada."


def test_territory_alone_at_bottom_level(conn):
    res = tools.get_forecast(conn, GetForecastIn(level="category_territory", territory="Canada"))
    assert set(rows_of(res, "series_id")) == {"Bikes|Canada"}
    assert "Accessories|Canada" in res.meta.note


def test_horizon_one_gives_one_month_per_series(conn):
    res = tools.get_forecast(conn, GetForecastIn(level="category", horizon_months=1))
    assert [(r[0], r[3]) for r in res.rows] == [("Accessories", "2013-12"), ("Bikes", "2013-12")]


def test_one_bottom_series(conn):
    res = tools.get_forecast(conn, GetForecastIn(level="category_territory", category="Bikes",
                                                 territory="Canada"))
    assert res.rows == [
        ["Bikes|Canada", "Bikes", "Canada", "2013-12", 120, 150, 185, 125, 20.0],
        ["Bikes|Canada", "Bikes", "Canada", "2014-01", 112, 140, 172, 130, 7.7],
        ["Bikes|Canada", "Bikes", "Canada", "2014-02", 128, 160, 196, 132, 21.2],
    ]


def test_last_year_missing_gives_nulls(tmp_path):
    """A store with no actual for Bikes|Canada in 2013-02: no last year and no change for 2014-02.

    The pipeline zero-fills months, so the shared fixture has no gaps; this variant drops one row.
    """
    tables = fixture_rows()
    tables["actuals"] = [a for a in tables["actuals"]
                         if (a["series_id"], a["period"]) != ("Bikes|Canada", "2013-02")]
    conn = store.open_ro(store.write_store(tmp_path / "gap.sqlite", run=RUN, **tables))
    try:
        res = tools.get_forecast(conn, GetForecastIn(level="category_territory", category="Bikes",
                                                     territory="Canada"))
    finally:
        conn.close()
    assert res.rows[2] == ["Bikes|Canada", "Bikes", "Canada", "2014-02", 128, 160, 196, None, None]


def test_units_are_ints_and_percentages_one_decimal(conn):
    res = tools.get_forecast(conn, GetForecastIn(level="category_territory"))
    for row in res.rows:
        assert all(type(v) is int for v in row[4:7])
        assert row[8] is None or row[8] == round(row[8], 1)
    for row in tools.forecast_vs_actual(conn, ForecastVsActualIn(level="total")).rows:
        assert row[5] is None or row[5] == round(row[5], 1)


def test_helpers():
    assert tools.last_year("2014-01") == "2013-01"
    assert tools.change_pct(940, 800) == 17.5
    assert tools.change_pct(940, 0) is None and tools.change_pct(940, None) is None
    assert tools.units(900.0) == 900 and type(tools.units(900.0)) is int
    assert tools.units(12.5) == 12.5 and tools.units(None) is None


# ------------------------------------------------------------------ forecast_vs_actual: refusals
def test_forecast_vs_actual_range(conn):
    res = tools.forecast_vs_actual(conn, ForecastVsActualIn(level="total", from_period="2013-10",
                                                            to_period="2013-11"))
    assert res.rows == [["total", "2013-10", 1575, 1529, 46, 3.0, "yes"],
                        ["total", "2013-11", 1540, 1547, -7, 0.5, "yes"]]


@pytest.mark.parametrize("args, status", [
    ({"level": "category", "from_period": "2013-11", "to_period": "2013-10"}, "no_data"),   # empty range
    ({"level": "category", "from_period": "2015-01"}, "no_data"),
    ({"level": "category_territory", "category": "Bikes"}, "no_data"),     # no bottom-level history
    ({"level": "category", "category": "Helmets"}, "unknown_series"),
    ({"level": "category", "territory": "Canada"}, "unknown_series"),
    ({"level": "category_territory", "category": "Accessories", "territory": "Canada"}, "too_short"),
])
def test_forecast_vs_actual_refusals(conn, args, status):
    res = tools.forecast_vs_actual(conn, ForecastVsActualIn(**args))
    assert res.status == status and res.rows == []
    assert res.meta.source == "backtest"


# ------------------------------------------------------------------ explain / backtest: refusals
@pytest.mark.parametrize("series_id, period, status", [
    ("Helmets", "2014-01", "unknown_series"),
    ("Bikes", "2014-03", "out_of_horizon"),        # past the horizon
    ("Bikes", "2013-11", "out_of_horizon"),        # a past month has no forecast
    ("Accessories|Canada", "2014-01", "too_short"),
])
def test_explain_forecast_refusals(conn, series_id, period, status):
    res = tools.explain_forecast(conn, ExplainForecastIn(series_id=series_id, period=period))
    assert res.status == status and res.rows == []


def test_backtest_report_unknown_model(conn):
    res = tools.backtest_report(conn, BacktestReportIn(model_name="prophet"))
    assert res.status == "no_data" and res.rows == []
