"""The front door as a Lambda function behind a function URL (auth NONE): one event, one answer.

    handler(event)      # a function URL event (payload 2.0) in, a function URL response out

No web server and no lifespan: each event becomes one ASGI request, driven to the end inside
``anyio.run`` (as ``forecasting/mcp_lambda.py`` does for MCP). The function URL's auth is NONE
because the agent card must be public; every other call is checked by our own door
(``door.py``) before the SDK sees it. Sign-in cannot be switched off: without its settings the
function refuses to start (``config.Settings.from_env``).

**Fresh app per event.** The SDK keeps per-task objects (its active-task registry) bound to the
event loop they were made in, and ``anyio.run`` makes a new loop per event. So each event gets
a new app; only the slow, loop-free parts are kept warm: the settings, the token verifiers (the
JWKS keys are cached), the DynamoDB and Lambda clients.

**Nothing is lost when Lambda freezes.** The executor stores the task and starts the worker
before the SDK queues its first event (``executor.py``), so when the answer is sent there is
no work left in the background.

**The address** of the agent (for its card) is the event's ``requestContext.domainName``, which
AWS sets; a ``Host`` header sent by the caller is replaced by it.

Light on purpose: this module and everything it imports load no pandas, no forecasting model
code, no warehouse download and no model provider (``tests/test_demand_boundary.py``).
"""

from __future__ import annotations

import base64
import json
from typing import Any
from urllib.parse import unquote

import anyio

import agentic_reporting.tracing as tracing
from demand_agent.app import Deps, build_app
from demand_agent.config import Settings
from demand_agent.door import CARD_PATH, MAX_BODY, Signin, route_of
from demand_agent.executor import Dispatch
from demand_agent.taskstore import DynamoTable, ReviewStore

_DEPS: Deps | None = None


def worker_event(task_id: str, trace_id: str) -> dict[str, Any]:
    """What the worker is started with. With tracing on it also carries ``traceparent``: the
    span that is current now (the door's), so the worker's spans hang under it in the caller's
    trace. Off: the event is as it always was."""
    event = {"task_id": task_id, "trace_id": trace_id}
    if (parent := tracing.traceparent()) is not None:
        event["traceparent"] = parent
    return event


def lambda_dispatch(function_name: str, client: Any = None) -> Any:
    """Start the worker: an asynchronous invoke. AWS accepts it (202) or this raises."""
    def dispatch(task_id: str, trace_id: str) -> None:
        nonlocal client
        if client is None:
            import boto3
            client = boto3.client("lambda")
        resp = client.invoke(FunctionName=function_name, InvocationType="Event",
                             Payload=json.dumps(worker_event(task_id, trace_id)).encode())
        if resp.get("StatusCode") != 202:
            raise RuntimeError(f"the worker was not started (status {resp.get('StatusCode')})")
    return dispatch


def deps_from(s: Settings, dispatch: Dispatch) -> Deps:
    """The agent in the cloud: tasks in DynamoDB, both tokens checked against the user pool."""
    from agentic_reporting.tokens import TokenVerifier
    return Deps(store=ReviewStore(DynamoTable(s.table)), dispatch=dispatch,
                signin=Signin(TokenVerifier(s.issuer, s.agent_client_id),
                              TokenVerifier(s.issuer, s.user_client_id), s.resource),
                token_url=s.token_url, resource=s.resource, daily_cap=s.daily_cap)


def cloud_deps() -> Deps:
    global _DEPS
    if _DEPS is None:
        s = Settings.from_env()
        _DEPS = deps_from(s, lambda_dispatch(s.worker_function))
    return _DEPS


def body_of(event: dict[str, Any]) -> bytes:
    raw = event.get("body") or ""
    return base64.b64decode(raw) if event.get("isBase64Encoded") else raw.encode("utf-8")


def to_scope(event: dict[str, Any], body: bytes) -> dict[str, Any]:
    """A function URL event as an ASGI HTTP scope; the host is the URL's own domain."""
    ctx = event.get("requestContext") or {}
    http = ctx.get("http") or {}
    host = ctx.get("domainName") or "localhost"
    headers = [(k.lower().encode("latin-1"), str(v).encode("latin-1"))
               for k, v in (event.get("headers") or {}).items()
               if k.lower() not in ("host", "content-length")]
    headers += [(b"host", host.encode("latin-1")), (b"content-length", str(len(body)).encode())]
    raw = event.get("rawPath") or "/"
    return {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": str(http.get("method", "GET")).upper(), "scheme": "https",
            "path": path_of(event), "raw_path": raw.encode(),
            "query_string": (event.get("rawQueryString") or "").encode(),
            "headers": headers, "client": (http.get("sourceIp", ""), 0), "server": (host, 443),
            "root_path": ""}


def path_of(event: dict[str, Any]) -> str:
    """The request path as ASGI defines it: percent-decoded, as a web server would hand it over
    (so ``/message%3Asend`` is ``/message:send`` here as under uvicorn). An encoded slash
    decodes to a real one, which matches no route: it cannot smuggle a second path segment."""
    return unquote(event.get("rawPath") or "/")


def _plain(status: int, error: str, message: str) -> dict[str, Any]:
    return {"statusCode": status, "headers": {"content-type": "application/json"},
            "body": json.dumps({"error": error, "message": message})}


async def handle(event: dict[str, Any], deps: Deps) -> dict[str, Any]:
    method = str(((event.get("requestContext") or {}).get("http") or {}).get("method", "GET")).upper()
    path = path_of(event)
    if not (path == CARD_PATH and method in ("GET", "HEAD")) and route_of(method, path) is None:
        return _plain(404, "not_found", "No such endpoint. The agent card lists what this agent "
                                        "offers.")
    body = body_of(event)
    if len(body) > MAX_BODY:
        return _plain(413, "too_large", f"The body is over {MAX_BODY} bytes.")
    app = build_app(deps)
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
            for k, val in message.get("headers", []):
                headers[k.decode("latin-1")] = val.decode("latin-1")
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))
            if not message.get("more_body"):
                done.set()

    await app(to_scope(event, body), receive, send)
    return {"statusCode": status, "headers": headers, "body": b"".join(chunks).decode("utf-8"),
            "isBase64Encoded": False}


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Lambda entry point (function URL, auth NONE: the door checks every call itself)."""
    try:
        return anyio.run(handle, event, cloud_deps())
    finally:
        tracing.flush()                    # Lambda freezes after the answer: send spans first
