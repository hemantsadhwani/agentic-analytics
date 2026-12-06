"""Forecast questions in the chatbot (ADR-0018): offline, fixture store, in-process MCP.

The tiny database below gives the value index its names (categories, a subcategory, a
product, regions, a country); the fixture forecast store (``forecasting/fixture_store.py``)
gives the numbers. No model is called: the picker is ``FakeToolPicker`` (a word table) or a
stub, the prose is ``FactsFakeProvider``.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp")

from agentic_reporting.chat import ask, main, render  # noqa: E402
from agentic_reporting.forecast_chat import (  # noqa: E402
    Forecasts,
    check_pick,
    hedge_problems,
    is_forecast_question,
    time_slots,
)
from agentic_reporting.providers import fake  # noqa: E402
from agentic_reporting.providers.base import LLMResponse, ToolPick, pick_tool  # noqa: E402
from agentic_reporting.providers.converse_provider import (  # noqa: E402
    BedrockConverseProvider,
    input_schema,
)
from forecasting import client, contracts, fixture_store, mcp_server, tools  # noqa: E402

SCHEMA = """
CREATE TABLE DimProductCategory (ProductCategoryKey INTEGER PRIMARY KEY,
  EnglishProductCategoryName TEXT);
CREATE TABLE DimProductSubcategory (ProductSubcategoryKey INTEGER PRIMARY KEY,
  EnglishProductSubcategoryName TEXT,
  ProductCategoryKey INTEGER REFERENCES DimProductCategory(ProductCategoryKey));
CREATE TABLE DimProduct (ProductKey INTEGER PRIMARY KEY, EnglishProductName TEXT, ModelName TEXT,
  Color TEXT, ProductSubcategoryKey INTEGER REFERENCES DimProductSubcategory(ProductSubcategoryKey));
CREATE TABLE DimSalesTerritory (SalesTerritoryKey INTEGER PRIMARY KEY, SalesTerritoryRegion TEXT,
  SalesTerritoryCountry TEXT, SalesTerritoryGroup TEXT);
CREATE TABLE FactInternetSales (ProductKey INTEGER REFERENCES DimProduct(ProductKey),
  SalesTerritoryKey INTEGER REFERENCES DimSalesTerritory(SalesTerritoryKey),
  SalesOrderNumber TEXT, OrderQuantity INTEGER, SalesAmount REAL, TotalProductCost REAL,
  OrderDate TEXT);
CREATE TABLE FactResellerSales (ProductKey INTEGER REFERENCES DimProduct(ProductKey),
  SalesTerritoryKey INTEGER REFERENCES DimSalesTerritory(SalesTerritoryKey),
  SalesOrderNumber TEXT, OrderQuantity INTEGER, SalesAmount REAL, TotalProductCost REAL,
  OrderDate TEXT);
INSERT INTO DimProductCategory VALUES (1, 'Bikes'), (2, 'Accessories');
INSERT INTO DimProductSubcategory VALUES (1, 'Mountain Bikes', 1), (2, 'Helmets', 2);
INSERT INTO DimProduct VALUES (1, 'Mountain-200 Black, 38', 'Mountain-200', 'Black', 1),
  (2, 'Sport-100 Helmet, Red', 'Sport-100', 'Red', 2);
INSERT INTO DimSalesTerritory VALUES (1, 'Northwest', 'United States', 'North America'),
  (2, 'Canada', 'Canada', 'North America');
INSERT INTO FactInternetSales VALUES (1, 1, 'SO1', 2, 200.0, 120.0, '2013-11-20');
INSERT INTO FactResellerSales VALUES (2, 2, 'SO2', 5, 100.0, 60.0, '2013-11-28');
CREATE VIEW FactSales AS
  SELECT 'Internet' AS Channel, ProductKey, SalesTerritoryKey, SalesOrderNumber, OrderQuantity,
         SalesAmount, TotalProductCost, OrderDate FROM FactInternetSales
  UNION ALL
  SELECT 'Reseller' AS Channel, ProductKey, SalesTerritoryKey, SalesOrderNumber, OrderQuantity,
         SalesAmount, TotalProductCost, OrderDate FROM FactResellerSales;
"""


@pytest.fixture(scope="module")
def db(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("fcdb") / "aw.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()
    return path


@pytest.fixture(scope="module")
def fstore(tmp_path_factory) -> str:
    return str(fixture_store.build_store(tmp_path_factory.mktemp("fcstore") / "store.sqlite"))


class NoSQL:
    """The SQL writer must never be asked a forecast question."""
    name, model = "no-sql", "no-sql"

    def complete(self, **kw: Any) -> Any:
        raise AssertionError("a forecast question reached the SQL route")


def chat(q: str, db: Path, fstore: str | None, picker: Any = None, answer: Any = None,
         audit: Path | None = None):
    fc = Forecasts(fstore, picker or fake.FakeToolPicker()) if fstore else None
    return ask(q, db, NoSQL(), answer or fake.FactsFakeProvider(), forecasts=fc, audit=audit)


# --- step 1: routing ------------------------------------------------------------------------

@pytest.mark.parametrize("q", [
    "What demand do we expect for Bikes next quarter?", "Forecast for Bikes", "predicted units",
    "the outlook for Canada", "projected units next month", "How many bikes next month?",
    "units in the next 3 months", "units next year", "How accurate is the backtest?"])
def test_forecast_words_route_to_the_forecast_route(q: str) -> None:
    assert is_forecast_question(q)


@pytest.mark.parametrize("q", [
    "What were sales of Bikes last month?", "units sold in Canada in 2013",
    "profit this quarter vs last year", "Which products have no next model?"])
def test_history_questions_stay_on_the_sql_route(q: str) -> None:
    assert not is_forecast_question(q)


def test_no_forecasts_configured_is_a_plain_message_never_sql(db: Path) -> None:
    a = chat("What demand do we expect for Bikes next quarter?", db, None)
    assert (a.status, a.route, a.sql) == ("unavailable", "forecast", None)
    assert "not set up here" in a.text


def test_a_missing_store_is_unavailable(db: Path, tmp_path: Path) -> None:
    a = chat("Forecast for Bikes next month", db, str(tmp_path / "nowhere.sqlite"))
    assert a.status == "unavailable" and "no forecast store" in a.text


# --- answered questions: tool, arguments and every number against the fixture --------------

def numbers(table: list[list[Any]], col: int) -> list[Any]:
    return [r[col] for r in table]


def test_total_next_quarter(db: Path, fstore: str) -> None:
    a = chat("What demand do we expect next quarter?", db, fstore)
    assert a.status == "answered" and a.route == "forecast"
    assert a.tool["name"] == "get_forecast"
    assert a.tool["arguments"] == {"level": "total", "horizon_months": 3}
    assert numbers(a.rows, 5) == [1510, 1432, 1514]           # fixture p50, total
    assert a.answer_mode == "model" and a.check["ok"]
    for n in ("1,510", "1,432", "1,514"):
        assert n in a.text
    assert any("80% range" in s for s in a.assumptions)
    assert any("lightgbm_global version 1" in s and "2013-11" in s for s in a.assumptions)
    assert any(s.startswith("provenance: Forecast run fixture-") for s in a.assumptions)


def test_one_category_next_month_is_a_template(db: Path, fstore: str) -> None:
    a = chat("What is the forecast for Bikes next month?", db, fstore)
    assert a.tool["arguments"] == {"level": "category", "category": "Bikes", "horizon_months": 1}
    assert a.rows == [["Bikes", "Bikes", None, "2013-12", 490, 570, 655, 525, 8.6]]
    assert a.answer_mode == "template" and a.input_tokens > 0      # the pick cost tokens
    assert a.text.startswith("Forecast for Bikes, 2013-12: p10 490, p50 570, p90 655")


def test_category_and_territory(db: Path, fstore: str) -> None:
    a = chat("What demand do we expect for Bikes in Northwest next quarter?", db, fstore)
    assert a.tool["arguments"] == {"level": "category_territory", "category": "Bikes",
                                   "territory": "Northwest", "horizon_months": 3}
    assert numbers(a.rows, 5) == [420, 400, 430]


def test_a_territory_alone_shows_each_category_in_it(db: Path, fstore: str) -> None:
    a = chat("What demand do we expect in Northwest next month?", db, fstore)
    assert a.tool["arguments"] == {"level": "category_territory", "territory": "Northwest",
                                   "horizon_months": 1}
    assert [r[0] for r in a.rows] == ["Accessories|Northwest", "Bikes|Northwest"]
    assert any("has no forecast of its own" in s for s in a.assumptions)


def test_accuracy_question_picks_backtest_report(db: Path, fstore: str) -> None:
    a = chat("How accurate is the forecast?", db, fstore)
    assert (a.tool["name"], a.tool["arguments"]) == ("backtest_report", {})
    assert numbers(a.rows, 4)[:3] == [8.1, 10.4, 14.6] and a.check["ok"]


def test_explain_question_picks_explain_forecast(db: Path, fstore: str) -> None:
    a = chat("Why is the Bikes forecast for next month what it is?", db, fstore)
    assert a.tool["name"] == "explain_forecast"
    assert a.tool["arguments"] == {"series_id": "Bikes", "period": "2013-12"}
    assert a.rows == [["recent_level", 593, "up"], ["seasonality", -38, "down"],
                      ["trend", 15, "up"]]


def test_forecast_vs_actual_says_it_is_a_backtest(db: Path, fstore: str) -> None:
    a = chat("How did the forecast do for Bikes?", db, fstore)
    assert a.tool["arguments"] == {"level": "category", "category": "Bikes"}
    assert numbers(a.rows, 3) == [490, 586, 593]                     # actuals
    assert any("from the backtest" in s for s in a.assumptions)


def test_which_series_lists_every_series(db: Path, fstore: str) -> None:
    a = chat("Which series can you forecast?", db, fstore)
    assert (a.tool["name"], a.tool["arguments"]) == ("list_series", {})
    assert len(a.rows) == 7


# --- refusals and ask-backs -----------------------------------------------------------------

def test_a_subcategory_is_refused_with_its_category_offered(db: Path, fstore: str) -> None:
    a = chat("What is the forecast for Mountain Bikes next month?", db, fstore)
    assert a.status == "refused" and "product subcategory" in a.text and a.tool is None
    assert a.options == [{"label": "Bikes (product category)",
                          "rephrase": "What is the forecast for Bikes next month?"}]


def test_a_product_walks_up_two_levels_to_its_category(db: Path, fstore: str) -> None:
    a = chat("Forecast for Mountain-200 Black, 38 next month", db, fstore)
    assert a.status == "refused" and a.options[0]["rephrase"] == "Forecast for Bikes next month"


def test_a_country_is_refused_with_no_offer(db: Path, fstore: str) -> None:
    a = chat("What demand do we expect in United States next month?", db, fstore)
    assert a.status == "refused" and "sales territory country" in a.text and not a.options


def test_dollars_are_refused_and_the_units_rephrase_answers(db: Path, fstore: str) -> None:
    a = chat("What sales do we expect for Bikes next quarter?", db, fstore)
    assert a.status == "refused" and "units sold" in a.text and "Total sales (USD)" in a.text
    rephrase = a.options[0]["rephrase"]
    assert rephrase == "What units do we expect for Bikes next quarter?"
    b = chat(rephrase, db, fstore)
    assert b.status == "answered" and numbers(b.rows, 5) == [570, 540, 590]


def test_an_unknown_name_is_not_understood_never_the_total(db: Path, fstore: str) -> None:
    a = chat("Forecast for Atlas Laptop next month", db, fstore)
    assert a.status == "not_understood" and "Atlas Laptop" in a.text and not a.rows


def test_a_horizon_past_the_store_is_refused(db: Path, fstore: str) -> None:
    a = chat("Forecast for Bikes for the next 6 months", db, fstore)
    assert a.tool["arguments"]["horizon_months"] == 6                # passed through, honestly
    assert a.status == "refused" and "out_of_horizon" in a.text and not a.rows


def test_a_too_short_series_says_so(db: Path, fstore: str) -> None:
    a = chat("Forecast for Accessories in Canada next month", db, fstore)
    assert a.status == "refused" and "too_short" in a.text and "Accessories|Canada" in a.text


def test_a_named_month_is_refused_for_get_forecast(db: Path, fstore: str) -> None:
    a = chat("What is the forecast for Bikes in January 2014?", db, fstore)
    assert a.status == "refused" and a.tool["repaired"] and "next month" in a.text


def test_two_categories_at_once_are_refused(db: Path, fstore: str) -> None:
    a = chat("Forecast for Bikes and Accessories next month", db, fstore)
    assert a.status == "refused" and "one category" in a.text


# --- the pick check (pure: no MCP, no model) ------------------------------------------------

TOOLS = [{"name": n, "description": mcp_server.DESCRIPTIONS[n],
          "input_schema": tools.TOOL_FUNCTIONS[n][0].model_json_schema()} for n in contracts.TOOLS]
BIKES = {"level": "category", "category": "Bikes", "series_id": "Bikes", "horizon_months": 1,
         "period": "2013-12"}


@pytest.mark.parametrize("tool, args, resolved, words", [
    ("get_weather", {}, BIKES, "not a tool"),
    ("get_forecast", {"level": "region"}, {"level": "total"}, "arguments:"),
    ("get_forecast", {"category": "Bike", "level": "category", "horizon_months": 1}, BIKES,
     "category is 'Bike'"),
    ("get_forecast", {"level": "category", "horizon_months": 1}, BIKES, "category 'Bikes' was left"),
    ("get_forecast", {"level": "category", "category": "Bikes"}, BIKES, "horizon_months 1 was left"),
    ("get_forecast", {"horizon_months": 3}, {"level": "total"}, "level 'total' was left"),
    ("get_forecast", {**{k: BIKES[k] for k in ("level", "category", "horizon_months")},
                      "as_of": "2013-10"}, BIKES, "as_of is '2013-10'"),
    ("backtest_report", {}, BIKES, "cannot take the category 'Bikes'"),
    ("explain_forecast", {"series_id": "Bikes"}, {"level": "category", "category": "Bikes",
                                                  "series_id": "Bikes", "horizon_months": 3},
     "cannot take the period"),
])
def test_check_pick_names_every_problem(tool, args, resolved, words) -> None:
    problems = check_pick(tool, args, TOOLS, resolved)
    assert problems and any(words in p for p in problems), problems


@pytest.mark.parametrize("tool, args, resolved", [
    ("get_forecast", {"level": "category", "category": "Bikes", "horizon_months": 1}, BIKES),
    ("get_forecast", {"level": "category", "category": "Bikes"},          # 3 is the default
     {"level": "category", "category": "Bikes", "series_id": "Bikes", "horizon_months": 3}),
    ("list_series", {}, {"level": "total", "series_id": "total"}),        # null default = all
    ("explain_forecast", {"series_id": "Bikes", "period": "2013-12"}, BIKES),
    ("get_forecast", {"level": "category", "category": "Bikes", "horizon_months": 1,
                      "as_of": None}, BIKES),                             # the default, said out
])
def test_check_pick_accepts_a_faithful_pick(tool, args, resolved) -> None:
    assert check_pick(tool, args, TOOLS, resolved) == []


def test_time_words_count_from_the_last_month_the_model_saw() -> None:
    assert time_slots("next month", "2013-11")[0] == {"horizon_months": 1, "period": "2013-12"}
    assert time_slots("next quarter", "2013-11")[0] == {"horizon_months": 3}
    assert time_slots("next 2 quarters", "2013-12")[0] == {"horizon_months": 6}
    assert time_slots("last month", "2013-11")[0] == {"from_period": "2013-11",
                                                     "to_period": "2013-11", "period": "2013-11"}
    assert time_slots("q4 2013", "2013-11")[0] == {"from_period": "2013-10", "to_period": "2013-12"}
    assert time_slots("bikes", "2013-11") == ({}, None)


# --- negative controls: every faulty picker ends refused, nothing is called ---------------

@pytest.mark.parametrize("picker", [fake.DropsValuePicker(), fake.InventsValuePicker(),
                                    fake.UnknownToolPicker(), fake.SetsAsOfPicker()],
                         ids=lambda p: p.model)
@pytest.mark.parametrize("q", ["What is the forecast for Bikes next month?",
                               "What demand do we expect for Bikes in Northwest next quarter?",
                               "Why is the Bikes forecast for next month what it is?"])
def test_faulty_pickers_are_refused_after_one_repair(db, fstore, picker, q) -> None:
    a = chat(q, db, fstore, picker=picker)
    assert a.status == "refused" and a.tool["repaired"] and a.tool["problems"]
    assert a.forecast_meta is None and not a.rows                      # the tool was never called


def test_a_fabricated_number_never_reaches_the_answer(db: Path, fstore: str) -> None:
    a = chat("What demand do we expect next quarter?", db, fstore,
             answer=fake.FabricatingProvider())
    assert a.status == "answered" and a.answer_mode == "template"
    assert fake.FABRICATED not in a.text and not a.check["ok"]


class WillProvider(fake.FactsFakeProvider):
    """Writes "will" on the first draft only: the hedge rule sends it to repair."""
    def alter(self, text: str, messages: list[dict]) -> str:
        return text if fake.is_repair(messages) else text.replace("The forecast", "Demand will be")


def test_the_hedge_rule_repairs_a_forecast_stated_as_fact(db: Path, fstore: str) -> None:
    prov = WillProvider()
    a = chat("What demand do we expect next quarter?", db, fstore, answer=prov)
    assert len(prov.calls) == 2 and a.answer_mode == "model" and " will " not in a.text
    assert "do not use the word 'will'" in prov.calls[1]["messages"][0]["content"]


def test_hedge_rule_only_for_future_numbers() -> None:
    assert hedge_problems("Bikes 570.", ["p50"]) and not hedge_problems("Bikes 570.", ["actual"])
    assert hedge_problems("The forecast will be 570.", ["p50"]) == [
        "this is a forecast; do not use the word 'will'"]


# --- tool discovery: the chat uses the server's list, not a table of its own -------------

def test_list_tools_is_the_servers_list(fstore: str) -> None:
    listed = client.list_tools(store=fstore)
    assert [t["name"] for t in listed] == list(contracts.TOOLS)
    assert listed[1]["input_schema"]["properties"]["horizon_months"]["default"] == 3


class SeriesCount(contracts.BaseModel):
    model_config = contracts.ConfigDict(extra="forbid")
    level: contracts.Level | None = None


def series_count(conn, args: SeriesCount) -> contracts.ToolResult:
    _, rows = tools.fetch(conn, "SELECT level, COUNT(*) FROM series GROUP BY level ORDER BY 1")
    return tools.result("series_count", "ok", tools.make_meta(conn), rows)


class PicksSixth(fake.FakeToolPicker):
    def choose(self, question: str) -> str:
        return "series_count"


def test_a_sixth_server_tool_reaches_the_chat_with_no_chat_change(db, fstore, monkeypatch):
    """Add a tool the way a release would (contract, function, description); the chat code
    is untouched, and the tool is listed, picked, checked, called over MCP and answered."""
    monkeypatch.setattr(contracts, "TOOLS", (*contracts.TOOLS, "series_count"))
    monkeypatch.setitem(contracts.COLUMNS, "series_count", ["level", "series"])
    monkeypatch.setitem(tools.TOOL_FUNCTIONS, "series_count", (SeriesCount, series_count))
    monkeypatch.setitem(mcp_server.DESCRIPTIONS, "series_count", "How many series per level.")
    assert [t["name"] for t in client.list_tools(store=fstore)][-1] == "series_count"
    a = chat("How many series does the forecast have?", db, fstore, picker=PicksSixth())
    assert a.status == "answered" and a.tool["name"] == "series_count"
    assert a.rows == [["category", 2], ["category_territory", 4], ["total", 1]]


# --- the two pick paths ------------------------------------------------------------------

class StructuredOnly:
    """A provider with no native tool calling: it must get the tool list in the prompt."""
    name, model = "stub", "stub-1"

    def __init__(self) -> None:
        self.seen: list[str] = []

    def complete(self, *, system, messages, max_tokens, schema=None, cache_system=True):
        self.seen.append(messages[-1]["content"])
        pick = ToolPick(tool="list_series", arguments={})
        return LLMResponse(text=pick.model_dump_json(), parsed=pick, provider=self.name,
                           model=self.model, input_tokens=10, output_tokens=5, cost_usd=0.001,
                           structured_mode="native")


def test_structured_path_puts_the_tool_list_in_the_prompt() -> None:
    p = StructuredOnly()
    got = pick_tool(p, system="s", messages=[{"role": "user", "content": "q"}], tools=TOOLS,
                    max_tokens=50)
    assert (got.tool, got.path, got.cost_usd) == ("list_series", "structured", 0.001)
    assert "TOOLS_JSON:" in p.seen[0] and '"get_forecast"' in p.seen[0]


class _Err(Exception):
    def __init__(self, msg: str) -> None:
        super().__init__(msg)
        self.response = {"Error": {"Code": "ValidationException"}}


class Stub:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def converse(self, **kw):
        self.calls.append(kw)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def reply(text=None, tool=None, name="get_forecast"):
    content = ([{"text": text}] if text is not None else []) + (
        [{"toolUse": {"toolUseId": "t1", "name": name, "input": tool}}] if tool is not None else [])
    return {"output": {"message": {"content": content}},
            "usage": {"inputTokens": 100, "outputTokens": 20}}


def converse(stub: Stub) -> Any:
    return pick_tool(BedrockConverseProvider(model="deepseek.v3.2", client=stub), system="s",
                     messages=[{"role": "user", "content": "q"}], tools=TOOLS, max_tokens=50)


def test_native_path_sends_every_tool_and_forces_a_call() -> None:
    stub = Stub([reply(tool={"level": "total"})])
    got = converse(stub)
    assert (got.tool, got.arguments, got.path) == ("get_forecast", {"level": "total"}, "native")
    cfg = stub.calls[0]["toolConfig"]
    assert cfg["toolChoice"] == {"any": {}}
    assert [t["toolSpec"]["name"] for t in cfg["tools"]] == list(contracts.TOOLS)
    spec = cfg["tools"][1]["toolSpec"]["inputSchema"]["json"]
    assert spec["properties"]["category"] == {"type": "string", "default": None}
    assert "required" not in spec and got.cost_usd > 0


def test_native_path_falls_back_when_the_model_cannot_use_tools() -> None:
    pick = json.dumps({"tool": "list_series", "arguments": {}})
    got = converse(Stub([_Err("tool use is not supported"), reply(tool={"tool": "list_series",
                                                                       "arguments": {}},
                                                                 name="submit")]))
    assert (got.tool, got.path) == ("list_series", "structured")
    # text instead of a tool call: the structured path (its own forced tool, then the prompt)
    got = converse(Stub([reply(text="I think get_forecast."), reply(text="no"), reply(text=pick)]))
    assert (got.tool, got.path, got.input_tokens) == ("list_series", "structured", 300)


def test_input_schema_keeps_optional_arguments_optional() -> None:
    s = input_schema(contracts.GetForecastIn.model_json_schema())
    assert "title" not in s and "required" not in s
    assert s["properties"]["as_of"] == {"type": "string", "pattern": r"^\d{4}-\d{2}$",
                                        "default": None}


# --- show the work: render, audit, CLI ----------------------------------------------------

def test_render_and_audit_show_the_tool_call(db: Path, fstore: str, tmp_path: Path) -> None:
    log = tmp_path / "audit.jsonl"
    a = chat("What is the forecast for Bikes next month?", db, fstore, audit=log)
    out = render(a)
    assert 'get_forecast {"category": "Bikes", "horizon_months": 1, "level": "category"} over MCP' in out
    rec = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert rec["route"] == "forecast" and rec["forecast_run"] == "fixture-run-001"
    assert rec["tool"] == {"name": "get_forecast", "repaired": False, "arguments": {
        "level": "category", "category": "Bikes", "horizon_months": 1}}


def test_cli_exit_codes(db: Path, fstore: str, capsys) -> None:
    base = ["--db", str(db), "--audit", "", "--docs", "off"]
    assert main([*base, "--forecast-store", fstore, "Forecast for Bikes next month"]) == 0
    assert main([*base, "--forecast-store", fstore, "Forecast sales for Bikes next month"]) == 3
    assert main([*base, "--forecast-store", "off", "Forecast for Bikes next month"]) == 4
    assert "not set up here" in capsys.readouterr().out


def test_demand_alone_is_a_question_about_the_past() -> None:
    """ "Demand" with no forecast word and no future time phrase goes to the SQL route."""
    from agentic_reporting.forecast_chat import is_forecast_question

    assert not is_forecast_question("What was demand for Bikes last month?")
    assert is_forecast_question("What demand do we expect for Bikes next quarter?")


def test_only_tools_that_fit_the_question_are_offered():
    """Live on AWS (5 Dec 2026) Gemma chose forecast_vs_actual for a 'next quarter' question.
    A tool that cannot take the period asked for is not offered; none fitting = all offered."""
    from agentic_reporting.forecast_chat import fitting_tools

    def tool(name, props, required=()):
        return {"name": name, "input_schema": {"properties": {p: {} for p in props},
                                               "required": list(required)}}
    tools = [tool("get_forecast", ["category", "territory", "horizon_months", "level"]),
             tool("forecast_vs_actual", ["category", "territory", "from_period", "to_period"]),
             tool("explain_forecast", ["series_id", "period"], ["series_id", "period"])]
    future = {"category": "Bikes", "territory": "Germany", "horizon_months": 3}
    assert [t["name"] for t in fitting_tools(tools, future)] == ["get_forecast"]
    past = {"category": "Bikes", "from_period": "2013-01", "to_period": "2013-03"}
    assert [t["name"] for t in fitting_tools(tools, past)] == ["forecast_vs_actual"]
    assert fitting_tools(tools, {"category": "Bikes", "budget": 1, "period": "x", "x": 1}) != []
