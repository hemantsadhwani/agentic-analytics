"""How the service replies: JSON, one server-sent event, and every error in one shape."""

from __future__ import annotations

import json
from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response
from starlette.exceptions import HTTPException as StarletteHTTPException

KEEPALIVE_S = 5.0        # a comment line on the stream this often, so proxies keep it open


def reply(code: int, body: Any) -> Response:
    """JSON exactly as the Lambda handlers wrote it: same encoder, never cached."""
    return Response(content=json.dumps(body, default=str), status_code=code,
                    media_type="application/json", headers={"cache-control": "no-store"})


def sse(event: str, data: dict[str, Any]) -> str:
    """One server-sent event as text: its name, then its data as JSON."""
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def flush_traces() -> None:
    """Send the trace now."""
    from agentic_reporting.core import tracing
    tracing.flush()      # Lambda freezes after the response; send spans first


async def bad_input(_: Request, exc: RequestValidationError) -> Response:
    """A request that fails its model: 400 with the first problem, where it is and what."""
    first = exc.errors()[0] if exc.errors() else {}
    where = ".".join(str(x) for x in first.get("loc", ())[1:]) or "body"
    return reply(400, {"error": "bad_request", "message": f"{where}: {first.get('msg', 'invalid')}"})


async def http_error(_: Request, exc: StarletteHTTPException) -> Response:
    """Every HTTP error in the one error shape; a wrong method is a 404, as an unknown path is."""
    names = {404: "not_found", 405: "not_found", 401: "not_signed_in", 403: "forbidden", 503: "not_set_up"}
    code = 404 if exc.status_code == 405 else exc.status_code
    body = {"error": names.get(exc.status_code, "error")}
    if exc.detail and code not in (404,):
        body["message"] = str(exc.detail)
    return reply(code, body)
