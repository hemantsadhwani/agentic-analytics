"""The tickets MCP server: two tools, ``open_ticket`` and ``ticket_status`` (ADR-0055).

    server = build_server(tickets_from_env())       # an MCP server; tickets_lambda.py serves it

Built like the forecast server (``forecasting/mcp_server.py``): each tool's schemas are the models of
``tickets_contract.py``, and every call goes to one ``TicketBackend``. An error the caller can read is a
tool error with one plain line. The line never holds a secret or an address.

The server cannot see the approval. AWS lets only two roles call its function: the tower's step role,
which opens a ticket after a person's yes, and the service, which reads the status (``tickets.tf``).
"""

from __future__ import annotations

import logging
import os
from typing import Any

import anyio
from mcp import types
from mcp.server import Server
from mcp.shared.exceptions import MCPError
from pydantic import BaseModel, ValidationError

from agentic_reporting.agents.action import jira_client
from agentic_reporting.agents.action.ticket_items import TicketItems
from agentic_reporting.agents.action.ticket_opening import TicketOpening
from agentic_reporting.agents.action.tickets_contract import (
    TOOLS,
    OpenTicketIn,
    TicketBackend,
    TicketStatusIn,
    TicketsUnavailable,
)
from agentic_reporting.agents.action.tickets_jira import JiraTickets
from agentic_reporting.core.store import StateStore
from forecasting.mcp_server import error_result, validation_reason

SERVER_NAME = "tickets"
INSTRUCTIONS = "Open one ticket for an approved case, and read how a ticket is doing."
NO_TICKET = "There is no such ticket."
BROKEN = "The ticket system failed. The case still waits. Try again later."
log = logging.getLogger(__name__)


def tickets_over(state: StateStore) -> TicketOpening:
    """Both stores over the state table; Jira only when its secret is configured."""
    jira = None
    if jira_client.is_on():
        jira = JiraTickets(jira_client.JiraClient(jira_client.account_from_env()),
                           product=os.environ["PRODUCT_URL"])
    return TicketOpening(TicketItems(state), jira)


def tool_definitions() -> list[types.Tool]:
    """The two tools as MCP lists them, with the contract's schemas."""
    return [types.Tool(name=name, description=tool.description,
                       input_schema=tool.input.model_json_schema(),
                       output_schema=tool.output.model_json_schema(), annotations=_annotations(tool.writes))
            for name, tool in TOOLS.items()]


def _annotations(writes: bool) -> types.ToolAnnotations:
    return types.ToolAnnotations(read_only_hint=not writes, destructive_hint=False, idempotent_hint=True,
                                 open_world_hint=True)


def run_tool(tickets: TicketBackend, name: str, arguments: dict[str, Any]) -> types.CallToolResult:
    """Check the arguments, do the call, and give the result or one plain line."""
    try:
        request = TOOLS[name].input.model_validate(arguments)
    except ValidationError as error:
        return error_result(f"invalid arguments for {name}: {validation_reason(error)}")
    try:
        answer = _do(tickets, request)
    except TicketsUnavailable as error:
        return error_result(str(error))
    except LookupError:
        return error_result(NO_TICKET)
    except Exception as error:  # noqa: BLE001  the caller gets a plain line, the log the kind of error
        log.error("tickets: %s failed: %s", name, type(error).__name__)
        return error_result(BROKEN)
    return types.CallToolResult(content=[types.TextContent(text=answer.model_dump_json())],
                                structured_content=answer.model_dump(mode="json"))


def _do(tickets: TicketBackend, request: BaseModel) -> BaseModel:
    if isinstance(request, OpenTicketIn):
        return tickets.open(request)
    if isinstance(request, TicketStatusIn):
        return tickets.status(request.ticket_id)
    raise TypeError(type(request).__name__)


def build_server(tickets: TicketBackend) -> Server:
    """The MCP server object, ready for a Lambda or an in-process client."""

    async def list_tools(ctx: Any, params: types.PaginatedRequestParams | None) -> types.ListToolsResult:
        return types.ListToolsResult(tools=tool_definitions())

    async def call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        if params.name not in TOOLS:
            raise MCPError(code=types.INVALID_PARAMS,
                           message=f"unknown tool {params.name!r}; the tools are {', '.join(TOOLS)}")
        return await anyio.to_thread.run_sync(run_tool, tickets, params.name, params.arguments or {})

    return Server(SERVER_NAME, version="1.0.0", instructions=INSTRUCTIONS,
                  on_list_tools=list_tools, on_call_tool=call_tool)
