"""The tickets MCP server as its own Lambda function (``aref-<env>-tickets``, ``tickets.tf``).

The same way in as the forecast server's function (``forecasting/mcp_lambda.py``): one MCP request per
invocation, behind a function URL where AWS checks the caller's signature first. Its role is the only
one that may read the Jira secret. It reads the secret on each call, so a new token works at once.
"""

from __future__ import annotations

from functools import cache
from typing import Any

import anyio

from agentic_reporting.agents.action.tickets_server import build_server, tickets_over
from agentic_reporting.core.store import StateStore, open_from_env
from forecasting.mcp_lambda import answer


@cache
def _state() -> StateStore:
    """The state table, opened on the first call and kept while the worker is warm."""
    return open_from_env()


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Lambda entry point (function URL, IAM auth)."""
    return anyio.run(answer, event, build_server(tickets_over(_state())))
