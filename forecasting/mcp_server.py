"""The forecast MCP server: five read-only tools over the forecast store.

    python -m forecasting.mcp_server --store forecasting/out/forecast_store.sqlite            # stdio
    python -m forecasting.mcp_server --store <path> --transport http --port 8765              # HTTP

Why the low-level ``mcp.server.Server`` and not the decorator API (``MCPServer``)? The
decorator API builds a tool's input schema from the Python function's parameters. Our
inputs are already written down as Pydantic models in ``contracts.py``, so here each tool's
input schema *is* ``<Model>.model_json_schema()`` and its output schema *is*
``ToolResult.model_json_schema()``. Two handlers do all the work: one lists the tools, one
calls a tool. Nothing is hidden behind a decorator.

Every call opens the store read-only, runs the pure function from ``tools.py`` and closes the
connection. A call returns the ``ToolResult`` twice: as ``structuredContent`` (checked by the
client against the output schema) and as JSON text, for clients that only read text.

Errors, from the caller's point of view:

* a business refusal (unknown series, horizon too long) is a normal result with a status;
* arguments the input model rejects, or a missing store file, is a tool error
  (``isError: true``) with a one-line reason, never a stack trace;
* an unknown tool name is a protocol error (JSON-RPC ``-32602``), as the MCP spec asks.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

import anyio
import uvicorn  # serves the HTTP transport; installed with the mcp package
from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.shared.exceptions import MCPError
from pydantic import ValidationError

from forecasting import contracts, store
from forecasting.tools import TOOL_FUNCTIONS

SERVER_NAME = "forecast-store"
INSTRUCTIONS = ("Read-only demand forecasts (monthly units) from a batch forecast store. Every tool returns "
                "a table with a status and provenance; a status other than 'ok' is a refusal, not an error.")

DESCRIPTIONS = {
    "list_series": "List the forecast series (total, category, category|territory) with their months of "
                   "history and status. Use it first: the other tools refuse names that are not listed here.",
    "get_forecast": f"Get p10/p50/p90 unit forecasts for up to {contracts.HORIZON} months ahead, with the "
                    "same month last year and the change in percent. The server refuses (status, no rows) "
                    "rather than guesses: unknown names, too-short series, too long a horizon, stale data.",
    "forecast_vs_actual": "Compare one-month-ahead backtest forecasts with what actually happened in past "
                          "months: error, absolute percent error and whether the actual fell inside the "
                          "80% interval. Unknown names are refused with a status, never guessed.",
    "explain_forecast": "Break one forecast (series_id and YYYY-MM period) into named drivers whose units "
                        "add up to its p50, largest first. Unknown series or periods are refused (a status).",
    "backtest_report": "Show backtest accuracy per model and level (WAPE, MASE, bias, 80% coverage, "
                       "skill vs the best baseline at that level, in percent), champion first. "
                       "An unknown model is refused with a status.",
}
READ_ONLY = types.ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True,
                                  open_world_hint=False)


def resolve_store(path: str | Path | None = None) -> Path:
    """The store path: the argument, else ``FORECAST_STORE``, else ``store.DEFAULT_STORE``."""
    return Path(path or os.environ.get("FORECAST_STORE") or store.DEFAULT_STORE).resolve()


def tool_definitions() -> list[types.Tool]:
    """The five tools as MCP sees them, named exactly as in ``contracts.TOOLS``."""
    output_schema = contracts.ToolResult.model_json_schema()
    return [types.Tool(name=name, description=DESCRIPTIONS[name],
                       input_schema=TOOL_FUNCTIONS[name][0].model_json_schema(),
                       output_schema=output_schema, annotations=READ_ONLY)
            for name in contracts.TOOLS]


def error_result(message: str) -> types.CallToolResult:
    """A tool error the caller (or an LLM) can read and correct."""
    return types.CallToolResult(content=[types.TextContent(text=message)], is_error=True)


def validation_reason(exc: ValidationError) -> str:
    """``horizon_months: Input should be greater than or equal to 1`` (no input values echoed)."""
    return "; ".join(f"{'.'.join(str(p) for p in e['loc']) or 'arguments'}: {e['msg']}" for e in exc.errors())


def run_tool(store_path: Path, name: str, arguments: dict[str, Any]) -> types.CallToolResult:
    """Validate the arguments, open the store read-only, run the tool, close the store."""
    input_model, function = TOOL_FUNCTIONS[name]
    try:
        args = input_model.model_validate(arguments)
    except ValidationError as exc:
        return error_result(f"invalid arguments for {name}: {validation_reason(exc)}")
    if not store_path.is_file():
        return error_result(f"no forecast store at {store_path}; run the forecasting pipeline first "
                            f"or set FORECAST_STORE to the store file")
    conn = store.open_ro(store_path)
    try:
        answer = function(conn, args)
    finally:
        conn.close()
    return types.CallToolResult(content=[types.TextContent(text=answer.model_dump_json())],
                                structured_content=answer.model_dump(mode="json"))


def build_server(store_path: str | Path | None = None) -> Server:
    """The MCP server object, ready for stdio, HTTP or an in-process client."""
    path = resolve_store(store_path)

    async def list_tools(ctx: Any, params: types.PaginatedRequestParams | None) -> types.ListToolsResult:
        return types.ListToolsResult(tools=tool_definitions())

    async def call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        if params.name not in TOOL_FUNCTIONS:
            known = ", ".join(contracts.TOOLS)
            raise MCPError(code=types.INVALID_PARAMS,
                           message=f"unknown tool {params.name!r}; the tools are {known}")
        # SQLite blocks; a worker thread keeps the server's event loop free for other requests.
        return await anyio.to_thread.run_sync(run_tool, path, params.name, params.arguments or {})

    return Server(SERVER_NAME, version="1.0.0", instructions=INSTRUCTIONS,
                  on_list_tools=list_tools, on_call_tool=call_tool)


async def serve_stdio(server: Server) -> None:
    """Serve one client over stdin/stdout. Only protocol messages go to stdout."""
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def serve_http(server: Server, host: str, port: int) -> None:
    """Serve streamable HTTP at ``http://<host>:<port>/mcp``: stateless, plain JSON responses.

    Stateless means no session is kept between requests, so any copy of the server (a Lambda,
    a second pod) can answer any request.
    """
    app = server.streamable_http_app(stateless_http=True, json_response=True, host=host)
    uvicorn.run(app, host=host, port=port, log_level="warning")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m forecasting.mcp_server",
                                     description="Serve the forecast store over MCP, read-only.")
    parser.add_argument("--store", help=f"store file (default: $FORECAST_STORE, else {store.DEFAULT_STORE})")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    server = build_server(args.store)
    if args.transport == "http":
        serve_http(server, args.host, args.port)
    else:
        anyio.run(serve_stdio, server)


if __name__ == "__main__":
    main()
