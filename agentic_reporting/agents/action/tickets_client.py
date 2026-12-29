"""The caller's side of the tickets MCP server. The act step and the approval desk use it.

    tickets = tickets_from_env(state)           # over HTTP when TICKETS_MCP_URL is set, else in process
    tickets.open(request)                       # tools/call open_ticket
    tickets.status("SCT-12")                    # tools/call ticket_status

Over HTTP every request is signed with this function's own AWS role. In process (a local run, the tests)
it is the same server and the same messages, without the network.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx2
from mcp import Client, MCPError
from mcp import types as mcp_types
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel

from agentic_reporting.agents.action.tickets_contract import (
    TOOLS,
    OpenedTicket,
    OpenTicketIn,
    TicketState,
    TicketStatusIn,
    TicketsUnavailable,
)
from agentic_reporting.agents.action.tickets_server import IN_PROCESS, NO_TICKET, build_server, tickets_over
from agentic_reporting.core import tracing
from agentic_reporting.core.store import StateStore
from forecasting.client import SigV4, run_sync

OPEN_SECONDS = 65.0                     # longer than the tickets function may live
STATUS_SECONDS = 8.0                    # a person waits for the case page
SILENT = "The ticket system does not answer. The case still waits. Try again in two minutes."


class TicketsOverMcp:
    """The two tools as plain functions. ``connect`` gives what an MCP client connects to."""

    def __init__(self, connect: Callable[[float], Any]) -> None:
        self.connect = connect

    def open(self, request: OpenTicketIn) -> OpenedTicket:
        """Open the ticket, or get the one this key opened before."""
        return OpenedTicket.model_validate(self._call("open_ticket", request, OPEN_SECONDS))

    def status(self, ticket_id: str) -> TicketState:
        """Where the ticket is; ``LookupError`` when there is no such ticket."""
        return TicketState.model_validate(
            self._call("ticket_status", TicketStatusIn(ticket_id=ticket_id), STATUS_SECONDS))

    def _call(self, tool: str, request: BaseModel, seconds: float) -> dict[str, Any]:
        with tracing.observation(tool, as_type="tool", metadata={"writes": TOOLS[tool].writes}):
            try:
                result = run_sync(_call_tool, self.connect(seconds), tool, request.model_dump(mode="json"))
            except* (httpx2.HTTPError, MCPError, OSError):
                result = None
            if result is None:
                raise TicketsUnavailable(SILENT)
            if result.is_error:
                texts = [part for part in result.content if isinstance(part, mcp_types.TextContent)]
                said = " ".join(part.text for part in texts)
                raise LookupError(said) if said == NO_TICKET else TicketsUnavailable(said)
            return result.structured_content


async def _call_tool(target: Any, tool: str, arguments: dict[str, Any]) -> mcp_types.CallToolResult:
    async with Client(target) as client:
        return await client.call_tool(tool, arguments)


@asynccontextmanager
async def _signed(url: str, seconds: float) -> AsyncIterator[Any]:
    """Streamable HTTP with this role's signature on every request, and a limit on the wait."""
    async with (httpx2.AsyncClient(auth=SigV4(), timeout=httpx2.Timeout(seconds, connect=5.0)) as http,
                streamable_http_client(url, http_client=http) as streams):
        yield streams


def tickets_from_env(state: StateStore) -> TicketsOverMcp:
    """The tickets server of this environment: the function at ``TICKETS_MCP_URL``, else one in process
    over ``state``."""
    if url := os.environ.get("TICKETS_MCP_URL"):
        return TicketsOverMcp(lambda seconds: _signed(url, seconds))
    server = build_server(tickets_over(state), IN_PROCESS)
    return TicketsOverMcp(lambda seconds: server)
