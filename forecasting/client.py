"""The door to the forecast MCP server: a synchronous ``call_tool`` and ``list_tools``.

    from forecasting.client import call_tool, list_tools
    table = call_tool("get_forecast", {"level": "category", "horizon_months": 3},
                      store="forecasting/out/forecast_store.sqlite")
    table["status"], table["columns"], table["rows"], table["meta"]
    tools = list_tools(store="forecasting/out/forecast_store.sqlite")
    tools[0]["name"], tools[0]["description"], tools[0]["input_schema"]

``list_tools`` is the MCP ``tools/list`` request. The report graph does not need it (its
tool and arguments are fixed in a spec). The chatbot does: a model picks the tool from this
list (ADR-0018), so a tool added to the server reaches the chat with no change in chat code.

The report graph's nodes are plain sync functions, and the MCP SDK is async. So each call
opens a real MCP client session, makes one request and closes it, inside its own event loop
(``anyio.run``). If the calling thread already runs an event loop (a notebook, an async
web handler), the call is made on a short-lived worker thread instead, because one thread
cannot run two event loops. Loops in other threads are never touched.

Three transports, one protocol:

* ``inprocess`` (default; tests and CI): ``mcp.Client`` connected to ``build_server(store)``
  in memory. The same server handlers and the same request and result shapes as the wire,
  with no subprocess.
* ``stdio``: starts ``python -m forecasting.mcp_server --store <store>`` with this Python
  and talks JSON-RPC over its stdin/stdout, as a desktop MCP client would.
* ``http``: streamable HTTP at the URL in ``FORECAST_MCP_URL`` (for example
  ``http://127.0.0.1:8765/mcp``). With ``FORECAST_MCP_AUTH=iam`` every request is signed
  with AWS SigV4 (``SigV4`` below), for the MCP Lambda behind an IAM-auth function URL
  (``forecasting/mcp_lambda.py``, ADR-0023).

Two kinds of failure are kept apart:

* a **programming mistake in a report spec** (unknown tool, arguments the input model
  rejects) raises ``ValueError`` before anything is sent;
* a **business refusal** (unknown series, too long a horizon) is not an error: it comes back
  as a normal table with a status and no rows. A server-side failure (for example, no store
  file) raises ``RuntimeError`` with the server's one-line message.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import AsyncIterator, Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import httpx2  # the MCP SDK's HTTP client library; installed with the mcp package
from mcp import Client, MCPError, StdioServerParameters
from mcp import types as mcp_types
from mcp.client.streamable_http import streamable_http_client
from pydantic import ValidationError

from forecasting import contracts
from forecasting.mcp_server import build_server, resolve_store, validation_reason
from forecasting.tools import TOOL_FUNCTIONS

TRANSPORTS = ("inprocess", "stdio", "http")
REPO_ROOT = Path(__file__).resolve().parent.parent


def check_request(name: str, args: dict[str, Any]) -> None:
    """Raise ``ValueError`` for an unknown tool or arguments its input model rejects."""
    if name not in TOOL_FUNCTIONS:
        raise ValueError(f"unknown forecast tool {name!r}; the tools are {', '.join(contracts.TOOLS)}")
    try:
        TOOL_FUNCTIONS[name][0].model_validate(args)
    except ValidationError as exc:
        raise ValueError(f"invalid arguments for {name}: {validation_reason(exc)}") from exc


def server_target(store: str | None, transport: str) -> Any:
    """What ``mcp.Client`` connects to: a server object, a subprocess recipe, or a URL."""
    if transport == "inprocess":
        return build_server(store)
    if transport == "stdio":
        return StdioServerParameters(
            command=sys.executable,
            args=["-m", "forecasting.mcp_server", "--store", str(resolve_store(store))],
            cwd=REPO_ROOT,                              # so ``-m forecasting...`` is found
            env={"PYTHONDONTWRITEBYTECODE": "1"})       # a one-call server needs no .pyc files
    url = os.environ.get("FORECAST_MCP_URL")     # transport == "http"
    if not url:
        raise RuntimeError("transport 'http' needs FORECAST_MCP_URL, e.g. http://127.0.0.1:8765/mcp")
    if os.environ.get("FORECAST_MCP_AUTH", "").lower() == "iam":
        return signed_transport(url)
    return url


class SigV4(httpx2.Auth):
    """Sign each request with AWS Signature Version 4, as an IAM-auth Lambda function URL
    requires. The credentials come from the standard AWS chain (in a Lambda: its role).
    botocore does the signing; it is part of every Lambda Python runtime."""

    requires_request_body = True             # the signature covers a hash of the body

    def __init__(self, region: str | None = None, service: str = "lambda",
                 credentials: Any = None) -> None:
        self.region = region or os.environ.get("AWS_REGION") or "ap-south-1"
        self.service, self.credentials = service, credentials

    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, httpx2.Response, None]:
        from botocore.auth import SigV4Auth
        from botocore.awsrequest import AWSRequest

        creds = self.credentials
        if creds is None:
            import boto3
            creds = boto3.Session().get_credentials().get_frozen_credentials()
        signed = AWSRequest(method=request.method, url=str(request.url), data=request.content,
                            headers={"content-type": request.headers.get("content-type", "")})
        SigV4Auth(creds, self.service, self.region).add_auth(signed)
        for name in ("Authorization", "X-Amz-Date", "X-Amz-Security-Token"):
            if name in signed.headers:
                request.headers[name] = signed.headers[name]
        yield request


def http_client(auth: httpx2.Auth | None = None) -> httpx2.AsyncClient:
    """The HTTP client for the signed transport (a test swaps in one with a mock transport).
    Timeouts as the SDK's own default client: 30 s, and 300 s to read."""
    return httpx2.AsyncClient(auth=auth, timeout=httpx2.Timeout(30.0, read=300.0))


@asynccontextmanager
async def signed_transport(url: str) -> AsyncIterator[Any]:
    """Streamable HTTP with SigV4 on every request. The SDK closes only clients it made
    itself, so this one is opened and closed here."""
    async with http_client(SigV4()) as client, streamable_http_client(url, http_client=client) as streams:
        yield streams


async def call_async(name: str, args: dict[str, Any], store: str | None,
                     transport: str) -> mcp_types.CallToolResult:
    """Open a session, make one ``tools/call``, close the session.

    A protocol error is caught inside the session and raised after it closes, so the caller
    gets one plain ``RuntimeError`` instead of the session's task-group ``ExceptionGroup``.
    """
    async with Client(server_target(store, transport)) as client:
        try:
            return await client.call_tool(name, args)
        except MCPError as exc:
            error = exc
    raise RuntimeError(f"forecast server refused {name}: {error.message} (code {error.code})")


async def list_async(store: str | None, transport: str) -> mcp_types.ListToolsResult:
    """Open a session, make one ``tools/list`` request, close the session."""
    async with Client(server_target(store, transport)) as client:
        return await client.list_tools()


def run_sync(work: Any, *args: Any) -> Any:
    """Run the coroutine function ``work(*args)`` to the end from sync code, whatever the
    calling thread is doing."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:            # no loop in this thread: the usual case for a graph node
        return anyio.run(work, *args)
    with ThreadPoolExecutor(max_workers=1) as pool:     # this thread is busy running a loop
        return pool.submit(anyio.run, work, *args).result()


def call_tool(name: str, args: dict[str, Any], *, store: str | None = None,
              transport: str = "inprocess") -> dict[str, Any]:
    """Call one forecast tool and return its ``ToolResult`` as a plain dict.

    ``store`` is the store file (default: ``FORECAST_STORE``, then ``store.DEFAULT_STORE``);
    it is ignored for ``http``, where the server already knows its store.
    """
    check_request(name, args)
    if transport not in TRANSPORTS:
        raise ValueError(f"unknown transport {transport!r}; use one of {', '.join(TRANSPORTS)}")
    answer = run_sync(call_async, name, args, store, transport)
    text = " ".join(c.text for c in answer.content if isinstance(c, mcp_types.TextContent))
    if answer.is_error:
        raise RuntimeError(f"forecast server error in {name}: {text}")
    return contracts.ToolResult.model_validate(answer.structured_content).model_dump(mode="json")


def list_tools(store: str | None = None, transport: str = "inprocess") -> list[dict[str, Any]]:
    """The tools the server lists right now: ``name``, ``description`` and ``input_schema``
    (a JSON schema), in the server's order. Same transports and same store rule as
    ``call_tool``. Nothing here knows the tool names: they come from the server."""
    if transport not in TRANSPORTS:
        raise ValueError(f"unknown transport {transport!r}; use one of {', '.join(TRANSPORTS)}")
    listed = run_sync(list_async, store, transport)
    return [{"name": t.name, "description": t.description or "", "input_schema": t.input_schema}
            for t in listed.tools]
