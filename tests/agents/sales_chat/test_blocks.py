"""Typed blocks (ADR-0031): the rules that turn a checked answer into what the page draws.

What is proved here:

* each chart rule, on answer bodies sampled from the live dev site (8 Dec 2026) and on the
  shapes the forecast tools return: one number is a tile, a category and a measure are bars,
  a time column is a line, two periods are bars with both, a forecast with its interval is a
  band, anything else is the table alone; every chart has its table twin;
* not answered: a clarifying question is a ``Question``; a refusal is a ``Notice`` with the
  body's other ways to ask; documents give ``Sources``;
* **no invented numbers**: over every golden question of every route (SQL, compare, documents,
  forecast, graph) answered offline, every number in every block is a number of the body;
* every ``AnswerState`` validates, and ``python -m agentic_reporting.agents.sales_chat.blocks --schema``
  prints a
  valid JSON Schema (the web types are generated from it).
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from agentic_reporting.agents.sales_chat.blocks import (
    BASIS,
    MAX_BARS,
    AnswerState,
    Band,
    Bars,
    Kpis,
    Line,
    Notice,
    Question,
    Share,
    Sources,
    Summary,
    Table,
    Tile,
    Working,
    blocks_from_answer,
    human,
)

ROOT = Path(__file__).resolve().parents[3]
GOLDEN = ROOT / "eval" / "datasets" / "golden"
AW = ROOT / "samples" / "adventureworks.sqlite"
CHECK_OK = {"ok": True, "numbers_checked": 3, "unsupported": []}


def body(**over: Any) -> dict[str, Any]:
    """An answer body as ``/api/ask`` sends it (``demo_api.public``), answered on the SQL route."""
    b: dict[str, Any] = {
        "status": "answered", "question": "q", "text": "An answer.", "route": "sql",
        "sql": "SELECT 1", "columns": [], "rows": [], "rows_truncated": False, "options": [],
        "assumptions": ["a"], "understood": [], "citations": [], "check": None, "compare": None,
        "metric": {"name": "internet_sales", "label": "Internet sales (USD)"},
        "filters": [], "time_range": {"start": "2013-01-01", "end": "2013-12-31"},
        "data_as_of": "2014-01-28", "tables": ["FactInternetSales"], "tool": None,
        "model": "fake/sql-fake-1", "cost_usd": 0.0, "latency_ms": 12}
    b.update(over)
    return b


def kinds(state: AnswerState) -> list[str]:
    return [b.type for b in state.blocks]


def only(state: AnswerState, cls: type) -> Any:
    found = [b for b in state.blocks if isinstance(b, cls)]
    assert len(found) == 1, kinds(state)
    return found[0]


# --- bodies sampled from the live dev site, 8 Dec 2026 --------------------------------------

BY_CATEGORY = body(columns=["EnglishProductCategoryName", "internet_sales"],
                   rows=[["Accessories", 668241.53], ["Bikes", 15359502.36], ["Clothing", 323806.45]],
                   check=CHECK_OK)
BY_YEAR = body(columns=["year", "internet_sales"],
               rows=[["2010", 43421.04], ["2011", 7075525.93], ["2012", 5842485.2],
                     ["2013", 16351550.34], ["2014", 45694.72]], check=CHECK_OK)
COMPARE_5 = body(
    metric={"name": "total_sales", "label": "Total sales (USD)"},
    columns=["EnglishProductName", "total_sales", "total_sales_earlier", "change", "change_pct"],
    rows=[["Mountain-200 Black, 38", 622110.28, 445064.12, 177046.16, 39.8],
          ["Mountain-200 Black, 42", 511352.23, 384928.01, 126424.22, 32.8],
          ["Mountain-200 Silver, 38", 487404.12, 382722.39, 104681.73, 27.4],
          ["Road-250 Black, 44", 300000.5, None, None, None],
          ["Mountain-200 Silver, 42", 452291.79, 389154.45, 63137.34, 16.2]],
    time_range={"start": "2013-07-01", "end": "2013-09-30"},
    compare={"relation": "year_earlier", "rule": "the same dates a year earlier",
             "second_range": {"start": "2012-07-01", "end": "2012-09-30"},
             "second_sql": "SELECT 2"}, check={"ok": True, "numbers_checked": 20, "unsupported": []})
COMPARE_1 = body(
    metric={"name": "total_sales", "label": "Total sales (USD)"},
    columns=["SalesTerritoryRegion", "total_sales", "total_sales_earlier", "change", "change_pct"],
    rows=[["Canada", 6137317.9, 5274329.04, 862988.86, 16.4]],
    time_range={"start": "2013-01-01", "end": "2013-11-29"},
    compare={"relation": "year_earlier", "rule": "r",
             "second_range": {"start": "2012-01-01", "end": "2012-11-29"}, "second_sql": "SELECT 2"})
DOCUMENTS = body(route="documents", sql=None, metric=None, time_range=None, tables=[],
                 citations=[{"id": "product:touring-1000",
                             "title": "Product model Touring-1000 (Touring Bikes, Bikes)"},
                            {"id": "product:road-150", "title": "Product model Road-150"}],
                 check={"ok": True, "numbers_checked": 0, "unsupported": []})
TOOL = {"name": "get_forecast", "arguments": {"level": "category", "category": "Bikes"},
        "path": "native", "repaired": True, "problems": ["level is wrong."],
        "resolved": {"level": "category", "category": "Bikes", "horizon_months": 3}}
REFUSED_FORECAST = body(status="refused", route="forecast", sql=None, metric=None, time_range=None,
                        text="Forecasts are in units sold, not Total sales (USD).", tool=TOOL,
                        options=[{"label": "units sold",
                                  "rephrase": "What units do we expect for Bikes next quarter?"}])
FORECAST_COLS = ["series_id", "category", "territory", "period", "p10", "p50", "p90",
                 "same_period_last_year", "change_vs_last_year_pct"]
FORECAST = body(route="forecast", sql=None, metric=None, time_range=None, columns=FORECAST_COLS,
                understood=[{"words": "forecast", "meaning": "Units sold, forecast", "detail": "",
                             "source": "governed metric"}],
                rows=[["Bikes", "Bikes", None, "2013-12", 490, 570, 655, 525, 8.6],
                      ["Bikes", "Bikes", None, "2014-01", 465, 540, 620, 490, 10.2],
                      ["Bikes", "Bikes", None, "2014-02", 508, 590, 676, 542, 8.9]])


# --- the chart rules ---------------------------------------------------------------------------

def test_one_category_and_one_measure_is_bars_with_the_table_twin():
    s = blocks_from_answer(BY_CATEGORY)
    assert kinds(s) == ["summary", "kpis", "bars", "share", "table", "working"]
    bars = only(s, Bars)
    assert bars.labels == ["Bikes", "Accessories", "Clothing"]            # largest first
    assert bars.series[0].values == [15359502.36, 668241.53, 323806.45]
    assert bars.title == "Internet sales (USD) by Product Category" and bars.category == "Product Category"
    assert bars.measure == "Internet sales (USD)" and bars.more == 0 and bars.change_pct is None
    t = only(s, Table)
    assert t.columns == BY_CATEGORY["columns"] and t.rows == BY_CATEGORY["rows"] and not t.truncated
    assert only(s, Summary).checked is True
    k = only(s, Kpis)
    assert [(i.label, i.value) for i in k.items] == [
        ("Total", 16351550.34), ("Top: Bikes", 15359502.36), ("Smallest: Clothing", 323806.45)]
    assert k.items[1].note == "93.9% of the total" and k.basis == BASIS
    sh = only(s, Share)
    assert sh.labels == ["Bikes", "Accessories", "Clothing"] and sh.total == 16351550.34
    assert sh.pct == [93.9, 4.1, 2.0]


def test_ratios_get_no_total_and_no_share():
    s = blocks_from_answer(body(columns=["EnglishProductCategoryName", "gross_margin_pct"],
                                rows=[["Bikes", 40.1], ["Components", 12.3]],
                                metric={"name": "gross_margin_pct", "label": "Gross margin (% of sales)"}))
    assert kinds(s) == ["summary", "bars", "table", "working"]


def test_a_label_and_a_time_is_split_by_period():
    rows = [[c, str(y), v * (y - 2009)] for c, v in [("Bikes", 100), ("Clothing", 10)]
            for y in (2010, 2011, 2012)]
    s = blocks_from_answer(body(columns=["EnglishProductCategoryName", "CalendarYear", "sales"],
                                rows=rows))
    assert kinds(s) == ["summary", "kpis", "line", "share", "table", "working"]
    line = only(s, Line)
    assert line.x == ["2010", "2011", "2012"] and [x.name for x in line.series] == ["Bikes", "Clothing"]
    assert line.series[0].values == [100, 200, 300]
    k = only(s, Kpis)
    assert [(i.label, i.value) for i in k.items] == [
        ("Total", 660), ("Latest (2012)", 330), ("Top product category", "Bikes")]
    assert k.items[1].change_pct == 50.0
    two = blocks_from_answer(body(columns=["region", "year", "sales"],
                                  rows=[["A", "2012", 1], ["B", "2013", 2]]))
    assert kinds(two) == ["summary", "kpis", "bars", "share", "table", "working"]
    assert [x.name for x in only(two, Bars).series] == ["2012", "2013"]


# --- who wrote the summary, and the check on the words shown (8 Dec 2026) ---------------------

CHECK_FAILED = {"ok": False, "numbers_checked": 1, "unsupported": []}


@pytest.mark.parametrize("mode, check, written_by, checked, rejected", [
    ("model", CHECK_OK, "model", True, False),            # the model's sentence, passed
    ("template", None, "code", None, False),             # one row, or a forecast over months
    ("template", CHECK_FAILED, "code", None, True),      # the model failed; code wrote this
    ("template", CHECK_OK, "code", None, True),          # passed numbers, failed the hedge rule
    ("quote", CHECK_FAILED, "quote", None, True),        # documents: the passage, as written
    (None, CHECK_FAILED, None, False, False),            # an older body: as before
    (None, None, None, None, False),
])
def test_the_summary_says_who_wrote_it_and_never_fails_code_text(mode, check, written_by,
                                                                 checked, rejected):
    b = body(columns=BY_CATEGORY["columns"], rows=BY_CATEGORY["rows"], check=check)
    if mode is not None:
        b["answer_mode"] = mode
    s = blocks_from_answer(b)
    summ = only(s, Summary)
    assert (summ.written_by, summ.checked, summ.model_text_rejected) == (written_by, checked,
                                                                          rejected)
    # the model's failed verdict stays in Working, about the sentence that was not used
    w = only(s, Working)
    assert (w.check.ok if w.check else None) == (check["ok"] if check else None)
    if w.check is not None:      # used: is the checked sentence the one shown?
        assert w.check.used == ({"model": True, "template": False, "quote": False}.get(mode))


def test_every_template_fallback_route_marks_code_text_not_failed():
    """The SQL route's fallback (chat/model_sentence.py), the forecast route's (write_answer) and
    the documents route's quote all carry the model's failed check with code's words."""
    for route in ("sql", "forecast", "documents"):
        for mode in ("template", "quote"):
            summ = only(blocks_from_answer(body(route=route, answer_mode=mode,
                                                columns=BY_CATEGORY["columns"],
                                                rows=BY_CATEGORY["rows"], check=CHECK_FAILED)),
                        Summary)
            assert summ.checked is None and summ.model_text_rejected


def test_more_than_twelve_bars_leaves_the_rest_to_the_table():
    rows = [[f"P{i:02d}", float(i)] for i in range(20)]
    s = blocks_from_answer(body(columns=["EnglishProductName", "sales"], rows=rows, rows_truncated=True))
    bars = only(s, Bars)
    assert bars.labels == [f"P{i:02d}" for i in range(19, 19 - MAX_BARS, -1)]
    assert bars.more == 20 - MAX_BARS
    assert "kpis" not in kinds(s) and "share" not in kinds(s)        # not every row: no total
    assert only(s, Table).rows == rows and only(s, Table).truncated is True


def test_a_time_column_is_a_line():
    s = blocks_from_answer(BY_YEAR)
    assert kinds(s) == ["summary", "kpis", "line", "table", "working"]
    line = only(s, Line)
    assert line.x == ["2010", "2011", "2012", "2013", "2014"] and line.x_label == "year"
    assert line.series[0].values == [r[1] for r in BY_YEAR["rows"]]
    assert line.title == "Internet sales (USD) by year"


def test_time_like_by_value_too():
    s = blocks_from_answer(body(columns=["OrderMonth", "sales"],
                                rows=[["2013-01", 1.5], ["2013-02", 2.5], ["2013-Q3", 3.5]]))
    assert only(s, Line).x == ["2013-01", "2013-02", "2013-Q3"]
    s = blocks_from_answer(body(columns=["d", "sales"], rows=[["2013-01-01", 1], ["2013-01-02", 2]]))
    assert "line" in kinds(s)


def test_one_row_one_number_is_a_tile():
    s = blocks_from_answer(body(columns=["internet_sales"], rows=[[1085632.65]]))
    tile = only(s, Tile)
    assert tile.value == 1085632.65 and tile.label == "Internet sales (USD)"
    assert tile.note == "2013-01-01 to 2013-12-31" and tile.earlier is None and tile.change is None
    s = blocks_from_answer(body(columns=["SalesTerritoryRegion", "gross_margin"],
                                rows=[["Central", 14849.1]]))
    assert only(s, Tile).label == "Central"


def test_no_data_is_the_table_alone():
    s = blocks_from_answer(body(columns=["sales"], rows=[[None]], text="No internet sales matched."))
    assert kinds(s) == ["summary", "table", "working"]


def test_compare_one_row_is_a_tile_with_both_periods():
    s = blocks_from_answer(COMPARE_1)
    assert kinds(s) == ["summary", "tile", "table", "working"]
    tile = only(s, Tile)
    assert (tile.label, tile.value, tile.earlier, tile.change, tile.change_pct) == \
        ("Canada", 6137317.9, 5274329.04, 862988.86, 16.4)
    assert tile.note == "2013-01-01 to 2013-11-29 vs 2012-01-01 to 2012-11-29"
    assert tile.measure == "Total sales (USD)"
    assert only(s, Working).queries == ["SELECT 1", "SELECT 2"]           # both periods' SQL


def test_compare_in_percentage_points():
    s = blocks_from_answer(body(
        metric={"name": "gross_margin_pct", "label": "Gross margin (% of sales)"},
        columns=["gross_margin_pct", "gross_margin_pct_earlier", "change_pts"], rows=[[25.7, 18.2, 7.5]],
        filters=[{"values": ["Mountain Bikes"]}],
        compare={"relation": "year_earlier", "second_range": {"start": "2012-01-01", "end": "2012-12-31"},
                 "second_sql": "S2"}))
    tile = only(s, Tile)
    assert (tile.label, tile.value, tile.earlier, tile.change, tile.change_pct) == \
        ("Mountain Bikes", 25.7, 18.2, 7.5, None)
    assert "percentage points" in tile.note


def test_compare_many_rows_is_bars_with_two_series_and_the_change():
    s = blocks_from_answer(COMPARE_5)
    assert kinds(s) == ["summary", "bars", "table", "working"]
    bars = only(s, Bars)
    assert [x.name for x in bars.series] == ["2013-07-01 to 2013-09-30", "2012-07-01 to 2012-09-30"]
    assert bars.series[0].values == [r[1] for r in COMPARE_5["rows"]]
    assert bars.series[1].values == [r[2] for r in COMPARE_5["rows"]]     # None stays None
    assert bars.change_pct == [r[4] for r in COMPARE_5["rows"]]
    assert bars.title == "Total sales (USD) by Product"


def test_a_forecast_with_its_interval_is_a_band():
    s = blocks_from_answer(FORECAST)
    assert kinds(s) == ["summary", "band", "table", "working"]
    band = only(s, Band)
    assert band.x == ["2013-12", "2014-01", "2014-02"]
    assert (band.low, band.value, band.high) == ([490, 465, 508], [570, 540, 590], [655, 620, 676])
    assert band.title == "Forecast: Bikes" and band.measure == "Units sold, forecast"
    assert band.actual is None and "p10" in band.interval


def test_a_forecast_with_no_interval_falls_back_to_the_generic_rules():
    rows = [[*r[:4], None, r[5], None, r[7], r[8]] for r in FORECAST["rows"]]
    s = blocks_from_answer({**FORECAST, "rows": rows})
    line = only(s, Line)
    assert [x.name for x in line.series] == ["p50", "same period last year"]   # no percent series
    assert line.series[0].values == [570, 540, 590]


def test_forecast_vs_actual_is_a_line_of_the_two():
    s = blocks_from_answer(body(route="forecast", metric=None,
                                columns=["series_id", "period", "forecast_p50", "actual", "error",
                                         "abs_pct_error", "inside_interval"],
                                rows=[["Bikes", "2013-01", 520, 490, 30, 6.1, "yes"],
                                      ["Bikes", "2013-10", 640, 586, 54, 9.2, "no"]]))
    line = only(s, Line)
    assert [x.name for x in line.series] == ["forecast (p50)", "actual"]
    assert line.series[1].values == [490, 586] and line.x == ["2013-01", "2013-10"]


def test_several_forecast_series_are_the_table_alone():
    rows = [["Accessories|Northwest", "Accessories", "Northwest", "2013-12", 780, 900, 1030, 800, 12.5],
            ["Bikes|Northwest", "Bikes", "Northwest", "2013-12", 360, 420, 485, 400, 5.0]]
    assert kinds(blocks_from_answer({**FORECAST, "rows": rows})) == ["summary", "table", "working"]


def test_anything_else_is_the_table_alone():
    two_labels = body(columns=["driver", "contribution_units", "direction"],
                      rows=[["recent_level", 593, "up"], ["seasonality", -38, "down"]])
    two_measures = body(columns=["region", "sales", "orders"], rows=[["A", 1.5, 2], ["B", 3.5, 4]])
    for b in (two_labels, two_measures):
        assert kinds(blocks_from_answer(b)) == ["summary", "table", "working"], b["columns"]


# --- not answered ----------------------------------------------------------------------------

def test_a_clarifying_question_is_a_question_with_metric_choices():
    s = blocks_from_answer(body(status="clarify", route="none", sql=None, tables=[], assumptions=[],
                                text="Which margin do you mean?",
                                options=[{"label": "Total gross margin (USD)",
                                          "metric": "total_gross_margin"},
                                         {"label": "Gross margin (% of sales)",
                                          "metric": "gross_margin_pct"}]))
    assert kinds(s) == ["question"]
    q = only(s, Question)
    assert q.text == "Which margin do you mean?"
    assert [(c.label, c.metric, c.question) for c in q.choices] == [
        ("Total gross margin (USD)", "total_gross_margin", None),
        ("Gross margin (% of sales)", "gross_margin_pct", None)]


def test_a_refusal_is_a_notice_then_other_ways_to_ask_then_the_working():
    s = blocks_from_answer(REFUSED_FORECAST)
    assert kinds(s) == ["notice", "question", "working"]
    assert only(s, Notice).kind == "refused" and only(s, Notice).text == REFUSED_FORECAST["text"]
    c = only(s, Question).choices[0]
    assert (c.label, c.question, c.metric) == (
        "units sold", "What units do we expect for Bikes next quarter?", None)
    assert only(s, Working).tool == TOOL                   # the pick and its problems, as checked


@pytest.mark.parametrize("status, kind", [("refused", "refused"), ("unavailable", "unavailable"),
                                          ("limited", "limit"), ("not_understood", "error")])
def test_notice_kinds(status, kind):
    s = blocks_from_answer(body(status=status, route="none", sql=None, tables=[], assumptions=[],
                                text="No."))
    assert kinds(s) == ["notice"] and only(s, Notice).kind == kind


def test_documents_have_sources():
    s = blocks_from_answer(DOCUMENTS)
    assert kinds(s) == ["summary", "sources", "working"]
    assert [i.id for i in only(s, Sources).items] == ["product:touring-1000", "product:road-150"]
    assert only(s, Working).route == "documents" and only(s, Working).queries == []


def test_the_working_carries_the_graph_query():
    s = blocks_from_answer(body(route="graph", sql=None, cypher="MATCH (n) RETURN n.name",
                                columns=["v"], rows=[["Bayern"], ["Berlin"]], metric=None))
    assert only(s, Working).queries == ["MATCH (n) RETURN n.name"]
    assert kinds(s) == ["summary", "names", "table", "working"]      # names as chips, table twin


def test_human_column_names():
    assert human("EnglishProductCategoryName") == "Product Category"
    assert human("SalesTerritoryRegion") == "Sales Territory Region"
    assert human("same_period_last_year") == "same period last year"
    assert human("year") == "year" and human("Name") == "Name"


# --- no invented numbers, over every golden question of every route ----------------------------

def numbers(x: Any, skip: frozenset[str] = frozenset()) -> list[float]:
    if isinstance(x, bool) or x is None:
        return []
    if isinstance(x, int | float):
        return [x]
    if isinstance(x, dict):
        return [n for k, v in x.items() if k not in skip for n in numbers(v, skip)]
    if isinstance(x, list | tuple):
        return [n for v in x for n in numbers(v, skip)]
    return []


# ``version`` is the contract's version; ``more`` counts rows left to the table. Neither is a
# measure. Every other number in a block must be a number the body already carried, except
# in ``Kpis`` and ``Share``: code's arithmetic on the rows, checked below by recomputing it.
NOT_DATA = frozenset({"version", "more"})
DERIVED = {"kpis", "share"}


def assert_derived(state: AnswerState) -> None:
    """``Share``: the values sum to the total and each percentage is value / total. ``Kpis``:
    a "Total" is the sum of the chart's values (or the share's total)."""
    share = next((b for b in state.blocks if isinstance(b, Share)), None)
    if share:
        assert abs(sum(share.values) - share.total) < 0.01
        for v, pc in zip(share.values, share.pct, strict=True):
            assert abs(v / share.total * 100 - pc) <= 0.05
    for k in (b for b in state.blocks if isinstance(b, Kpis)):
        for item in k.items:
            if item.label == "Total":
                chart = next(b for b in state.blocks if isinstance(b, Bars | Line))
                sums = sum(v for s in chart.series for v in s.values if v is not None)
                assert abs(item.value - (share.total if share else sums)) < 0.01


def assert_copied(b: dict[str, Any]) -> AnswerState:
    state = blocks_from_answer(b)
    AnswerState.model_validate(json.loads(state.model_dump_json()))
    have = numbers(b)
    shown = [x for x in state.model_dump()["blocks"] if x["type"] not in DERIVED]
    invented = [n for n in numbers(shown, NOT_DATA) if not any(n == h for h in have)]
    assert not invented, (b["question"], invented)
    assert_derived(state)
    return state


@pytest.mark.parametrize("b", [BY_CATEGORY, BY_YEAR, COMPARE_5, COMPARE_1, DOCUMENTS, REFUSED_FORECAST,
                               FORECAST], ids=["category", "year", "compare5", "compare1", "documents",
                                               "refused", "forecast"])
def test_sampled_bodies_invent_no_number(b):
    assert_copied(b)


def _golden(name: str) -> list[dict[str, Any]]:
    data = json.loads((GOLDEN / name).read_text(encoding="utf-8"))
    return data["questions"] if isinstance(data, dict) else data


@pytest.fixture(scope="module")
def aw() -> Path:
    if not AW.is_file():
        pytest.skip("samples/adventureworks.sqlite not built (python samples/load_adventureworks.py)")
    return AW


def _seen(states: list[AnswerState]) -> set[str]:
    return {b.type for s in states for b in s.blocks}


def test_golden_sql_answers_invent_no_number(aw):
    from agentic_reporting.agents.sales_chat.chat import AskOptions, ask, get_providers
    from agentic_reporting.api.demo_api import public
    sql_p, ans_p = get_providers("fake", aw)
    states = [assert_copied(public(ask(q["question"], aw, sql_p, ans_p,
                                       options=AskOptions(metric=q.get("metric")))))
              for q in _golden("chat_questions_adventureworks.json")]
    assert {"summary", "tile", "bars", "line", "table", "working", "question", "notice"} <= _seen(states)
    assert {s.status for s in states} >= {"answered", "clarify", "refused", "not_understood"}


def test_golden_document_answers_invent_no_number(aw):
    from agentic_reporting.agents.sales_chat.chat import AskOptions, ask, documents_for, get_providers
    from agentic_reporting.agents.sales_chat.rag import FakeRagProvider
    from agentic_reporting.api.demo_api import public
    sql_p, ans_p = get_providers("fake", aw)
    docs = documents_for(aw, "retrieve", FakeRagProvider(), "fake")
    states = [assert_copied(public(ask(q["question"], aw, sql_p, ans_p, options=AskOptions(documents=docs))))
              for q in _golden("rag_questions_adventureworks.json")]
    assert "sources" in _seen(states)


def test_golden_forecast_answers_invent_no_number(aw, tmp_path):
    pytest.importorskip("mcp")
    pytest.importorskip("jsonschema")
    from agentic_reporting.agents.sales_chat.chat import AskOptions, ask
    from agentic_reporting.agents.sales_chat.forecast_chat import Forecasts
    from agentic_reporting.api.demo_api import public
    from agentic_reporting.core.providers.fake import FactsFakeProvider, FakeToolPicker
    from eval.fixture_store import build_store
    store = str(build_store(tmp_path / "fixture_store.sqlite"))
    states = []
    for q in _golden("chat_forecast_questions.json"):
        fc = None if "store" in q and q["store"] is None else Forecasts(store, FakeToolPicker())
        states.append(assert_copied(public(ask(q["question"], aw, None, FactsFakeProvider(),
                                               options=AskOptions(forecasts=fc)))))
    assert {"band", "line", "notice", "question"} <= _seen(states)
    assert {s.status for s in states} >= {"answered", "refused", "unavailable"}


def test_golden_graph_answers_invent_no_number(aw):
    """The graph route with a stand-in server whose rows are the reference SQL's answer."""
    pytest.importorskip("rdflib")
    from test_graph_chat import StubGraph

    from agentic_reporting.agents.sales_chat import graph_chat
    from agentic_reporting.agents.sales_chat.chat import knowledge
    from agentic_reporting.api.demo_api import public
    from agentic_reporting.core.providers.fake import FakeCypherProvider
    qs = [q for q in _golden("cypher_questions_adventureworks.json") if q["kind"] != "write"]
    writer = FakeCypherProvider({q["question"]: q["fake_cypher"] for q in qs})
    idx = knowledge(aw)[1]
    states = []
    with sqlite3.connect(aw) as con:
        for q in qs:
            cur = con.execute(q["reference_sql"])
            keys, rows = [d[0] for d in cur.description], [list(r) for r in cur.fetchall()]
            graph = graph_chat.Graph(StubGraph(keys, rows), writer)
            a = graph_chat.graph_answer(q["question"], idx, graph, aw)
            states.append(assert_copied(public(a)))
    assert {s.status for s in states} == {"answered"} and "table" in _seen(states)
    assert all(only(s, Working).queries for s in states)                  # the Cypher, as run


# --- the contract -------------------------------------------------------------------------------

def test_schema_cli_prints_a_valid_json_schema():
    jsonschema = pytest.importorskip("jsonschema")
    out = subprocess.run([sys.executable, "-m", "agentic_reporting.agents.sales_chat.blocks", "--schema"],
                         cwd=ROOT,
                         capture_output=True, text=True, encoding="utf-8", check=True).stdout
    schema = json.loads(out)
    jsonschema.Draft202012Validator.check_schema(schema)
    assert set(schema["$defs"]) >= {"Summary", "Tile", "Bars", "Line", "Band", "Table", "Sources",
                                    "Working", "Question", "Notice"}
    state = blocks_from_answer(COMPARE_5)
    jsonschema.Draft202012Validator(schema).validate(json.loads(state.model_dump_json()))


def test_a_sql_answer_code_wrote_after_the_model_failed_is_not_marked_failed(aw):
    """End to end on the SQL route: a writer that invents a number fails the check twice, code
    writes the text from the rows, and the page is told so (not "the number check failed")."""
    from agentic_reporting.agents.sales_chat.chat import ask, get_providers
    from agentic_reporting.api.demo_api import public
    from agentic_reporting.core.providers.fake import FABRICATED, FabricatingProvider
    sql_p, _ = get_providers("fake", aw)
    b = public(ask("Internet sales by sales territory group in Q3 2013", aw, sql_p,
                   FabricatingProvider()))
    s = blocks_from_answer(b)
    summ = only(s, Summary)
    assert b["answer_mode"] == "template" and FABRICATED not in summ.text
    assert (summ.written_by, summ.checked, summ.model_text_rejected) == ("code", None, True)
    assert only(s, Working).check.ok is False             # the sentence that was not used


def test_period_end():
    from agentic_reporting.agents.sales_chat.blocks import period_end
    assert period_end("2013") == "2013-12-31" and period_end("2012-02") == "2012-02-29"
    assert period_end("2013-Q3") == "2013-09-30" and period_end("2013-05-17") == "2013-05-17"
    assert period_end("Bikes") is None


def test_a_partial_last_period_is_not_compared_with_a_whole_one():
    """Data to 2014-01-28: 2014 holds one month, so the tile compares 2013 with 2012 and names
    2014 as partial; the line still draws every period returned."""
    rows = [["2012", 100], ["2013", 120], ["2014", 5]]
    s = blocks_from_answer(body(columns=["year", "sales"], rows=rows, data_as_of="2014-01-28"))
    k = only(s, Kpis)
    latest = next(i for i in k.items if i.label.startswith("Latest"))
    assert (latest.label, latest.value, latest.change_pct) == ("Latest full period (2013)", 120, 20.0)
    assert latest.note == "vs 2012; 2014 partial (data to 2014-01-28)"
    line = only(s, Line)
    assert line.x == ["2012", "2013", "2014"]
    assert (line.partial_periods, line.data_to) == (["2014"], "2014-01-28")
    whole = blocks_from_answer(body(columns=["year", "sales"], rows=rows, data_as_of="2014-12-31"))
    assert next(i for i in only(whole, Kpis).items if i.label.startswith("Latest")).label == "Latest (2014)"
    assert (only(whole, Line).partial_periods, only(whole, Line).data_to) == ([], None)


def test_a_grouped_graph_answer_is_counts_then_names_by_parent() -> None:
    s = blocks_from_answer({"status": "answered", "route": "graph", "text": "x",
                            "columns": ["Sales territory country", "State or province"],
                            "rows": [["France", "Essonne"], ["France", "Nord"], ["Germany", "Bayern"]]})
    assert kinds(s) == ["summary", "kpis", "names", "table", "working"]
    k = only(s, Kpis)
    assert [(i.label, i.value) for i in k.items] == [("States or provinces", 3),
                                                      ("Sales territory countries", 2)]
    n = s.blocks[2]
    assert [(g.label, g.items) for g in n.groups] == [("France", ["Essonne", "Nord"]),
                                                       ("Germany", ["Bayern"])]


def test_a_raw_cypher_alias_never_reaches_the_page() -> None:
    s = blocks_from_answer({"status": "answered", "route": "graph", "text": "x",
                            "columns": ["s.name"], "rows": [["A"], ["B"]]})
    assert s.blocks[1].item_label == "Name"
