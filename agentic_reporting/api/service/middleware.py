"""What every request passes through first: the CloudFront secret, the size limit, the access log."""

from __future__ import annotations

import hmac
import os
import time
import uuid
from typing import Any

from starlette.types import ASGIApp, Receive, Scope, Send

from agentic_reporting.api.demo_api import log
from agentic_reporting.api.service.contract import MAX_BODY
from agentic_reporting.api.service.replies import reply


class Guard:
    """Pure ASGI middleware in front of every /api route: the CloudFront secret, then the body
    cap. Pure ASGI (not BaseHTTPMiddleware) so streams pass through untouched."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        secret = os.environ.get("ORIGIN_SECRET")
        if secret and not hmac.compare_digest(headers.get("x-origin-verify", "").encode(),
                                              secret.encode()):
            await reply(403, {"error": "forbidden"})(scope, receive, send)
            return
        if scope["method"] == "POST":
            length = headers.get("content-length")
            if length is None or not length.isdigit():
                await reply(411, {"error": "length_required",
                                  "message": "Send a JSON body with a length."})(scope, receive, send)
                return
            if int(length) > MAX_BODY:
                too_large = {"error": "too_large", "message": "Request too large."}
                await reply(413, too_large)(scope, receive, send)
                return
        await self.app(scope, receive, send)


class AccessLog:
    """One JSON line per request: id, method, path, status, latency. No IP, no body, no token."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] == "/healthz":
            await self.app(scope, receive, send)
            return
        rid, t0, status = uuid.uuid4().hex[:12], time.perf_counter(), {"code": 500}

        async def send_logged(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                message.setdefault("headers", []).append((b"x-request-id", rid.encode()))
            await send(message)

        try:
            await self.app(scope, receive, send_logged)
        finally:
            log({"event": "http", "id": rid, "method": scope["method"], "path": scope["path"],
                 "status": status["code"], "latency_ms": int((time.perf_counter() - t0) * 1000)})
