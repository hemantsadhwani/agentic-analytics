"""The forecast MCP server through a real MCP client, and the sync helper the report graph uses.

Most tests talk to ``build_server(store)`` in process with ``mcp.Client`` (no subprocess).
One test spawns the real stdio server and one the real streamable-HTTP server.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import anyio
import pytest
from forecast_fixtures import build_store
from mcp import Client, MCPError

from forecasting import client, contracts, store, tools
from forecasting.mcp_server import build_server

ROOT = Path(__file__).resolve().parent.parent

# One call per tool, with the arguments a report spec might send.
CALLS = {
    "list_series": {},
    "get_forecast": {"level": "category", "horizon_months": 3},
    "forecast_vs_actual": {"level": "total", "from_period": "2013-01"},
    "explain_forecast": {"series_id": "Bikes", "period": "2014-01"},
    "backtest_report": {"model_name": "lightgbm_global"},
}
INPUT_PROPERTIES = {
    "list_series": {"level"},
    "get_forecast": {"level", "category", "territory", "horizon_months", "as_of"},
    "forecast_vs_actual": {"level", "category", "territory", "from_period", "to_period"},
    "explain_forecast": {"series_id", "period"},
    "backtest_report": {"model_name", "level"},
}


@pytest.fixture(scope="module")
def fstore(tmp_path_factory) -> str:
    return str(build_store(tmp_path_factory.mktemp("forecast") / "store.sqlite"))


def session(server, work):
    """Open an in-process MCP client session on ``server``, run ``work(client)``, close it."""
    async def run():
        async with Client(server) as mcp_client:
            return await work(mcp_client)
    return anyio.run(run)


def pure(fstore: str, name: str, args: dict) -> contracts.ToolResult:
    model, function = tools.TOOL_FUNCTIONS[name]
    conn = store.open_ro(fstore)
    try:
        return function(conn, model(**args))
    finally:
        conn.close()


# ------------------------------------------------------------------ the server, in process
def test_lists_exactly_the_five_tools(fstore):
    listed = session(build_server(fstore), lambda c: c.list_tools()).tools
    assert [t.name for t in listed] == list(contracts.TOOLS)
    for tool in listed:
        assert set(tool.input_schema["properties"]) == INPUT_PROPERTIES[tool.name]
        assert tool.input_schema.get("additionalProperties") is False      # extra="forbid"
        assert set(tool.output_schema["properties"]) == {"status", "columns", "rows", "meta"}
        assert tool.annotations.read_only_hint is True
        assert "refuse" in tool.description


def test_explain_forecast_requires_its_two_fields(fstore):
    listed = session(build_server(fstore), lambda c: c.list_tools()).tools
    explain = next(t for t in listed if t.name == "explain_forecast")
    assert set(explain.input_schema["required"]) == {"series_id", "period"}


@pytest.mark.parametrize("name", contracts.TOOLS)
def test_each_tool_returns_the_pure_function_table(fstore, name):
    res = session(build_server(fstore), lambda c: c.call_tool(name, CALLS[name]))
    assert res.is_error is False
    assert contracts.ToolResult.model_validate(res.structured_content) == pure(fstore, name, CALLS[name])
    assert json.loads(res.content[0].text) == res.structured_content     # plain clients read the text
    assert res.structured_content["status"] == "ok"


def test_business_refusal_is_a_status_not_an_error(fstore):
    res = session(build_server(fstore),
                  lambda c: c.call_tool("get_forecast", {"level": "category", "category": "Helmets"}))
    assert res.is_error is False
    assert res.structured_content["status"] == "unknown_series"
    assert res.structured_content["rows"] == []


def test_bad_arguments_are_a_clear_tool_error(fstore):
    res = session(build_server(fstore),
                  lambda c: c.call_tool("get_forecast", {"level": "region", "horizon_months": 0}))
    assert res.is_error is True
    text = res.content[0].text
    assert text.startswith("invalid arguments for get_forecast:")
    assert "level" in text and "horizon_months" in text and "Traceback" not in text


def test_unknown_argument_is_rejected(fstore):
    res = session(build_server(fstore), lambda c: c.call_tool("list_series", {"levle": "total"}))
    assert res.is_error is True and "levle" in res.content[0].text


def test_unknown_tool_is_a_protocol_error(fstore):
    async def call_unknown(mcp_client):
        try:
            await mcp_client.call_tool("get_weather", {})
        except MCPError as exc:
            return exc
    error = session(build_server(fstore), call_unknown)
    assert isinstance(error, MCPError)
    assert error.code == -32602 and "get_weather" in error.message


def test_missing_store_is_a_clear_error(tmp_path):
    missing = tmp_path / "nowhere.sqlite"
    res = session(build_server(missing), lambda c: c.call_tool("list_series", {}))
    assert res.is_error is True
    assert res.content[0].text.startswith(f"no forecast store at {missing.resolve()}")


def test_store_path_from_environment(fstore, monkeypatch):
    monkeypatch.setenv("FORECAST_STORE", fstore)
    res = session(build_server(), lambda c: c.call_tool("list_series", {"level": "total"}))
    assert res.structured_content["rows"][0][0] == "total"


# ------------------------------------------------------------------ the sync client helper
def test_call_tool_from_sync_code(fstore):
    table = client.call_tool("get_forecast", CALLS["get_forecast"], store=fstore)
    assert table == pure(fstore, "get_forecast", CALLS["get_forecast"]).model_dump(mode="json")
    assert table["rows"][0] == ["Accessories", "Accessories", None, "2013-12", 820, 940, 1070, 800, 17.5]


def test_call_tool_refusal_comes_back_as_a_table(fstore):
    table = client.call_tool("get_forecast", {"level": "total", "horizon_months": 6}, store=fstore)
    assert table["status"] == "out_of_horizon" and table["rows"] == []


@pytest.mark.parametrize("name, args, words", [
    ("get_weather", {}, "unknown forecast tool"),
    ("get_forecast", {"level": "region"}, "invalid arguments for get_forecast: level"),
    ("explain_forecast", {"series_id": "Bikes"}, "period: Field required"),
    ("explain_forecast", {"series_id": "Bikes", "period": "Jan 2014"}, "period"),
])
def test_call_tool_programming_mistakes_raise_value_error(fstore, name, args, words):
    with pytest.raises(ValueError, match=words):
        client.call_tool(name, args, store=fstore)


def test_call_tool_missing_store_raises_runtime_error(tmp_path):
    with pytest.raises(RuntimeError, match="no forecast store at"):
        client.call_tool("list_series", {}, store=str(tmp_path / "nowhere.sqlite"))


def test_call_tool_inside_a_running_event_loop(fstore):
    async def graph_node_called_from_async_code():
        return client.call_tool("list_series", {"level": "category"}, store=fstore)
    assert asyncio.run(graph_node_called_from_async_code())["status"] == "ok"


def test_call_tool_while_another_thread_runs_a_loop(fstore):
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    try:
        assert client.call_tool("list_series", {}, store=fstore)["status"] == "ok"
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=5)
        loop.close()


def test_call_tool_protocol_error_is_one_runtime_error(fstore, monkeypatch):
    """Skip the client-side check so the server itself rejects the unknown tool."""
    monkeypatch.setattr(client, "check_request", lambda name, args: None)
    with pytest.raises(RuntimeError, match=r"unknown tool 'get_weather'.*code -32602"):
        client.call_tool("get_weather", {}, store=fstore)


def test_server_imports_no_ml_library():
    code = ("import sys, forecasting.mcp_server, forecasting.client; "
            "heavy = {'pandas', 'numpy', 'sklearn', 'lightgbm', 'statsforecast', 'mlforecast', 'mlflow'}; "
            "print(sorted(heavy & {m.split('.')[0] for m in sys.modules}))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True,
                         env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert out.stdout.strip() == "[]"


def test_unknown_transport(fstore):
    with pytest.raises(ValueError, match="unknown transport"):
        client.call_tool("list_series", {}, store=fstore, transport="carrier-pigeon")


def test_http_needs_a_url(fstore, monkeypatch):
    monkeypatch.delenv("FORECAST_MCP_URL", raising=False)
    with pytest.raises(RuntimeError, match="FORECAST_MCP_URL"):
        client.call_tool("list_series", {}, transport="http")


# ------------------------------------------------------------------ real subprocess servers
def test_stdio_server_answers_a_forecast(fstore):
    table = client.call_tool("get_forecast", {"level": "total", "horizon_months": 1}, store=fstore,
                             transport="stdio")
    assert table["status"] == "ok"
    assert table["rows"] == [["total", None, None, "2013-12", 1340, 1510, 1690, 1325, 14.0]]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_http_server_answers_a_forecast(fstore, monkeypatch):
    port = free_port()
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    server = subprocess.Popen([sys.executable, "-m", "forecasting.mcp_server", "--store", fstore,
                               "--transport", "http", "--port", str(port)], cwd=ROOT, env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        monkeypatch.setenv("FORECAST_MCP_URL", f"http://127.0.0.1:{port}/mcp")
        table = client.call_tool("explain_forecast", CALLS["explain_forecast"], transport="http")
        assert table["rows"] == [["recent_level", 593, "up"], ["seasonality", -81, "down"],
                                 ["trend", 28, "up"]]
    finally:
        server.terminate()
        server.wait(timeout=10)
