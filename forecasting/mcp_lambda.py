"""The forecast MCP server as its own Lambda function, behind a function URL with IAM auth.

Optional (``var.mcp_lambda_enabled``, default off; ADR-0023). The chat Lambda normally calls
the forecast tools in-process. With this on, it calls them over HTTP instead, exactly as a
desktop MCP client or another team's agent would.

**Why this works in a Lambda.** MCP's streamable HTTP transport has a *stateless* mode with
plain JSON responses (``mcp_server.serve_http`` already serves it with uvicorn). In that mode:

* every POST carries one JSON-RPC message and gets one JSON reply. No server-sent event
  stream stays open, so a function that lives for one request is enough;
* no session is kept between requests, so any copy of the function can answer any request;
* the SDK's session manager runs a task group for the life of the server. Here the "life of
  the server" is one invocation: we start the manager, hand it the one request, and stop it.

So no web server and no adapter layer are needed. ``handle`` turns the function URL event
into an ASGI request (the standard Python web-server interface), passes it to the SDK's own
``StreamableHTTPSessionManager.handle_request``, and turns the ASGI reply back into the
function URL response. The tools, schemas and refusals are the same ``build_server`` as stdio.

**Auth.** The function URL uses ``AWS_IAM``: AWS checks a SigV4 signature before the function
runs. Only a role with ``lambda:InvokeFunctionUrl`` on this function gets through. The chat
Lambda signs its requests (``client.SigV4``; ``FORECAST_MCP_AUTH=iam``).

**The store** comes from S3 through the same ``StoreCache`` as the chat Lambda. No store yet:
every tool call is a tool error "no forecast store", which the chat reports as unavailable.
"""

from __future__ import annotations

import base64
import os
from pathlib import Path
from typing import Any

import anyio
from mcp.server import Server

from forecasting.mcp_server import build_server
from forecasting.remote_store import S3Object, StoreCache

PATH = "/mcp"
MAX_BODY = 1 << 20        # one JSON-RPC message; the SDK's own limit is 4 MiB
_CACHE: StoreCache | None = None


def store_cache() -> StoreCache:
    global _CACHE
    if _CACHE is None:
        remote = S3Object(os.environ["ARTIFACTS_BUCKET"],
                          os.environ.get("FORECAST_KEY", "forecast/forecast_store.sqlite"))
        _CACHE = StoreCache(remote,
                            Path(os.environ.get("FORECAST_LOCAL", "/tmp/forecast/forecast_store.sqlite")),
                            check_seconds=float(os.environ.get("FORECAST_CHECK_SECONDS", "300")))
    return _CACHE


def to_scope(event: dict[str, Any], body: bytes) -> dict[str, Any]:
    """A function URL event (payload 2.0) as an ASGI HTTP scope."""
    http = event.get("requestContext", {}).get("http", {})
    headers = [(k.lower().encode("latin-1"), str(v).encode("latin-1"))
               for k, v in (event.get("headers") or {}).items()]
    if not any(k == b"content-length" for k, _ in headers):
        headers.append((b"content-length", str(len(body)).encode()))
    return {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": http.get("method", "GET").upper(), "scheme": "https",
            "path": event.get("rawPath", "/"), "raw_path": event.get("rawPath", "/").encode(),
            "query_string": (event.get("rawQueryString") or "").encode(),
            "headers": headers, "client": (http.get("sourceIp", ""), 0), "server": None,
            "root_path": ""}


def body_of(event: dict[str, Any]) -> bytes:
    raw = event.get("body") or ""
    return base64.b64decode(raw) if event.get("isBase64Encoded") else raw.encode("utf-8")


async def handle(event: dict[str, Any], store: str | Path | None) -> dict[str, Any]:
    """One request to the forecast tools over ``store``."""
    return await answer(event, build_server(store))


async def answer(event: dict[str, Any], server: Server) -> dict[str, Any]:
    """One request through the SDK's stateless, JSON-response session manager. ``server`` is any MCP
    server: the tickets function uses this too (``agents/action/tickets_lambda.py``)."""
    from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

    if event.get("rawPath", "/").rstrip("/") != PATH:
        return {"statusCode": 404, "headers": {"content-type": "text/plain"}, "body": "not found"}
    body = body_of(event)
    if len(body) > MAX_BODY:
        return {"statusCode": 413, "headers": {"content-type": "text/plain"}, "body": "too large"}
    status, headers, chunks = 500, {}, []
    done = anyio.Event()
    delivered = False

    async def receive() -> dict[str, Any]:
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        await done.wait()                  # ASGI: after the body, wait until the reply is sent
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]
            for k, v in message.get("headers", []):
                headers[k.decode("latin-1")] = v.decode("latin-1")
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))
            if not message.get("more_body"):
                done.set()

    manager = StreamableHTTPSessionManager(app=server, json_response=True,
                                           stateless=True)
    async with manager.run():              # the server's task group lives for this one request
        await manager.handle_request(to_scope(event, body), receive, send)
    return {"statusCode": status, "headers": headers,
            "body": b"".join(chunks).decode("utf-8")}


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Lambda entry point (function URL, IAM auth)."""
    path = store_cache().current()
    # No store yet: point the server at a path that does not exist, so each tool call
    # answers the server's own "no forecast store" tool error.
    return anyio.run(handle, event, path or "/tmp/forecast/no-store-yet.sqlite")
