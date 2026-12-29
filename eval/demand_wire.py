"""The network between the two agents, for tests: a function URL in one process.

    net = FunctionUrl(deps)                                  # demand_agent.app.Deps
    http = httpx.Client(transport=net, base_url="https://agent.test")

Each request becomes the event a Lambda function URL delivers (payload 2.0) and goes through
the front door's own entry, ``demand_agent.lambda_front.handle``: one event, a new app, a new
event loop, as in the cloud. So a test that passes here passed through the code AWS will run,
not through a test server that keeps state between calls.
"""

from __future__ import annotations

from typing import Any

import anyio
import httpx

from demand_agent import lambda_front
from demand_agent.app import Deps

AGENT_URL = "https://agent.test"


class Clock:
    def __init__(self, t: float = 1_800_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class FunctionUrl(httpx.BaseTransport):
    def __init__(self, deps: Deps) -> None:
        self.deps = deps
        self.calls: list[tuple[str, str]] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path))
        event: dict[str, Any] = {
            "rawPath": request.url.path, "rawQueryString": request.url.query.decode(),
            "headers": dict(request.headers), "isBase64Encoded": False,
            "body": request.read().decode("utf-8"),
            "requestContext": {"domainName": request.url.host,
                               "http": {"method": request.method, "sourceIp": "203.0.113.9"}}}
        out = anyio.run(lambda_front.handle, event, self.deps)
        return httpx.Response(out["statusCode"], headers=out["headers"],
                              content=out["body"].encode("utf-8"), request=request)
