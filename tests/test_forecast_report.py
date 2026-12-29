"""Forecast numbers in a report (ADR-0013): a section whose rows come from a forecast tool.

The forecast store here is the fixture store (``eval/fixture_store.py``): literal
numbers, so every assertion can be checked by eye. Bikes, the category these tests ask for:

    period   p10  p50  p90  same_period_last_year  change_vs_last_year_pct
    2013-12  490  570  655  525                    8.6
    2014-01  465  540  620  490                    10.2
    2014-02  508  590  676  542                    8.9
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

pytest.importorskip("mcp")          # the forecast client talks MCP, in-process

from agentic_reporting.agents.report.graph import ReportRequest, build_graph, config, initial_state  # noqa: E402
from agentic_reporting.agents.report.render_html import chart_html  # noqa: E402
from agentic_reporting.core.check import check_section  # noqa: E402
from agentic_reporting.core.providers.fake import (  # noqa: E402
    FABRICATED,
    FabricatingProvider,
    FactsFakeProvider,
)
from agentic_reporting.data.forecast_source import fetch_section  # noqa: E402
from agentic_reporting.data.spec import SectionSpec, load_spec  # noqa: E402
from conftest import SALES_SPEC  # noqa: E402
from eval.fixture_store import build_store  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUTLOOK_SPEC = ROOT / "eval" / "datasets" / "specs" / "forecast_outlook.yaml"
BIKES = {"tool": "forecast.get_forecast",
         "args": {"level": "category", "category": "Bikes", "horizon_months": 3}}


@pytest.fixture()
def store(tmp_path: Path) -> Path:
    return build_store(tmp_path / "forecast_store.sqlite")


def run_report(tmp_path: Path, db: Path, provider, store: Path | str | None,
               spec: Path = OUTLOOK_SPEC) -> dict:
    """Run the graph end to end with no gate; return the final state."""
    graph = build_graph(provider=provider)
    request = ReportRequest(str(spec), db_path=str(db), out_dir=str(tmp_path / "out"),
                            provider=provider.name, no_gate=True, thread="f",
                            forecast_store=str(store) if store else None)
    graph.invoke(initial_state(request), config("f"))
    return graph.get_state(config("f")).values


def published(state: dict) -> tuple[str, str]:
    md_path = Path(state["published_path"])
    return md_path.read_text(encoding="utf-8"), md_path.with_suffix(".html").read_text(encoding="utf-8")


def section_text(md: str, heading: str) -> str:
    return md.split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0].split("\n---\n", 1)[0].strip()


# ------------------------------------------------------------------ the spec
def section(**kw) -> SectionSpec:
    return SectionSpec(**{"id": "outlook", "heading": "Outlook", "prompt": "p", **kw})


def test_a_section_needs_exactly_one_of_sql_or_source() -> None:
    with pytest.raises(ValidationError, match="section outlook: give exactly one of sql or source"):
        section(sql="SELECT 1", source=BIKES)
    with pytest.raises(ValidationError, match="section outlook: give exactly one of sql or source"):
        section()
    assert section(source=BIKES).sql is None and section(sql="SELECT 1").source is None


def test_an_unknown_tool_or_bad_args_fail_at_load_naming_the_section() -> None:
    with pytest.raises(ValidationError, match="section outlook: unknown forecast tool 'forecast.guess'"):
        section(source={"tool": "forecast.guess", "args": {}})
    with pytest.raises(ValidationError, match="section outlook: source tool 'get_forecast' must be"):
        section(source={"tool": "get_forecast", "args": {}})
    with pytest.raises(ValidationError, match="section outlook: bad args for forecast.get_forecast: level"):
        section(source={"tool": "forecast.get_forecast", "args": {"level": "planet"}})
    with pytest.raises(ValidationError, match="section outlook: bad args .*horizon"):
        section(source={"tool": "forecast.get_forecast", "args": {"horizon": 3}})   # a typo


def test_band_is_given_if_and_only_if_the_chart_is_a_band() -> None:
    with pytest.raises(ValidationError, match="needs band"):
        section(source=BIKES, chart={"type": "band", "x": "period", "y": ["p50"]})
    with pytest.raises(ValidationError, match="only for a chart of type band"):
        section(sql="SELECT 1", chart={"type": "line", "x": "m", "y": ["a"], "band": ["lo", "hi"]})
    ok = section(source=BIKES, chart={"type": "band", "x": "period", "y": ["p50"], "band": ["p10", "p90"]})
    assert ok.chart.band_label == "80% range"


def test_a_sql_only_spec_loads_without_the_forecasting_package(monkeypatch, tmp_path, sales_db) -> None:
    """``None`` in ``sys.modules`` makes any import of that module fail, as if not installed."""
    for name in [m for m in list(sys.modules) if m == "forecasting" or m.startswith("forecasting.")]:
        monkeypatch.setitem(sys.modules, name, None)
    monkeypatch.setitem(sys.modules, "forecasting", None)
    assert len(load_spec(SALES_SPEC).sections) == 4
    state = run_report(tmp_path, sales_db, FactsFakeProvider(), None, spec=SALES_SPEC)
    assert state["published_path"] and state["fetch_failures"] == {}
    with pytest.raises(ValidationError, match="section bikes_outlook: a forecast source needs"):
        load_spec(OUTLOOK_SPEC)


# ------------------------------------------------------------------ fetch: tool rows become facts
def test_tool_rows_become_the_same_facts_as_query_rows(store) -> None:
    query, meta, why = fetch_section(BIKES, str(store))
    assert why is None and meta["run_id"] == "fixture-run-001"
    assert [r[3] for r in query["rows"]] == ["2013-12", "2014-01", "2014-02"]
    assert query["facts"]["p50[0]"] == 570 and query["facts"]["p90[2]"] == 676
    assert query["facts"]["change_vs_last_year_pct[1]"] == 10.2
    assert query["dates_ok"] == [2013, 2014]          # the years of the period strings


def test_period_strings_do_not_confuse_the_checker(store) -> None:
    query, _, _ = fetch_section(BIKES, str(store))
    text = "In 2013-12 the forecast is 570 units, between 490 and 655, up 8.6% on 525."
    assert check_section(text, query["facts"], query["dates_ok"]).ok
    bad = check_section("In 2015-12 the forecast is 570 units.", query["facts"], query["dates_ok"])
    assert bad.unsupported == ["2015-12"]           # a year the rows never mention is flagged


def test_a_spec_mistake_reaching_fetch_stops_the_run(store) -> None:
    with pytest.raises(ValueError, match="invalid arguments"):
        fetch_section({"tool": "forecast.get_forecast", "args": {"level": "planet"}}, str(store))


# ------------------------------------------------------------------ the report, end to end
def test_forecast_section_is_drafted_checked_and_published_with_provenance(tmp_path, sales_db, store) -> None:
    state = run_report(tmp_path, sales_db, FactsFakeProvider(), store)
    assert state["checks"]["bikes_outlook"]["ok"] and state["unverified"] == []
    md, page = published(state)
    text = section_text(md, "Bikes outlook: next three months (units)")
    assert "570" in text and "2014-02" in text
    line = "Forecast run fixture- · model lightgbm_global v1 · trained through 2013-11 · data fixture00000"
    assert f"_{line}_" in text and line in page
    assert "`p50[0]` | 570" in md                    # cited in Sources like any query fact
    assert 'class="band"' in page


def test_a_made_up_forecast_number_is_rejected(tmp_path, sales_db, store) -> None:
    state = run_report(tmp_path, sales_db, FabricatingProvider(), store)
    assert FABRICATED in state["checks"]["bikes_outlook"]["unsupported"]
    md, page = published(state)
    assert FABRICATED not in md and FABRICATED not in page
    assert "[unverified]" in section_text(md, "Bikes outlook: next three months (units)")


def test_missing_store_skips_only_the_forecast_section(tmp_path, sales_db) -> None:
    provider = FactsFakeProvider()
    state = run_report(tmp_path, sales_db, provider, tmp_path / "no_such_store.sqlite")
    assert len(provider.calls) == 1                  # no model call for the forecast section
    md, page = published(state)
    text = section_text(md, "Bikes outlook: next three months (units)")
    assert text.startswith("_Not drafted: forecast unavailable (") and "no forecast store" in text
    assert "Forecast run" not in text                # the server never answered: no provenance
    assert "Not drafted: forecast unavailable" in page and 'class="band"' not in page
    assert state["checks"]["revenue_by_region"]["ok"] and "North" in md


def test_a_refusal_skips_only_the_forecast_section(tmp_path, sales_db, store) -> None:
    spec = tmp_path / "scooters.yaml"
    spec.write_text(OUTLOOK_SPEC.read_text(encoding="utf-8").replace("category: Bikes", "category: Scooters"),
                    encoding="utf-8")
    provider = FactsFakeProvider()
    state = run_report(tmp_path, sales_db, provider, store, spec=spec)
    assert state["fetch_failures"]["bikes_outlook"].startswith("unknown_series")
    assert len(provider.calls) == 1
    md, _ = published(state)
    text = section_text(md, "Bikes outlook: next three months (units)")
    assert ("_Not drafted: forecast unavailable "
            "(unknown_series: the forecast store has no such series)._") in text
    assert "_Forecast run fixture-" in text          # the server answered, so it is named


# ------------------------------------------------------------------ the band chart
def test_band_chart_draws_the_range_behind_both_lines(store) -> None:
    query, _, _ = fetch_section(BIKES, str(store))
    ch = {"type": "band", "x": "period", "y": ["p50", "same_period_last_year"], "band": ["p10", "p90"],
          "band_label": "80% range", "format": "count", "style": "emphasis",
          "labels": {"p50": "Forecast", "same_period_last_year": "Same month last year"}}
    svg = chart_html(query, ch)
    assert svg.count('class="band"') == 1 and svg.count('<path class="line') == 2
    assert svg.index('class="band"') < svg.index('<path class="line')     # behind the lines
    assert "80% range" in svg and "Forecast" in svg and "Same month last year" in svg
    assert "490 to 655" in svg                       # the range in the tooltip
    assert "Dec 13" in svg and "Feb 14" in svg       # x axis from the period column
