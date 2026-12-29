"""The tickets MCP server as its own Lambda function (``aref-<env>-tickets``, ``tickets.tf``).

The same way in as the forecast server's function (``forecasting/mcp_lambda.py``): one MCP request per
invocation, behind a function URL where AWS checks the caller's signature first. Its role is the only
one that may read the Jira secret. It reads the secret on each call, so a new token works at once.

Both tools share one address, and AWS cannot tell them apart. So this function looks at the role that AWS
names in the event, and only a role listed in ``TICKETS_WRITERS`` may open a ticket. The event can be
trusted because ``tickets.tf`` lets a role call the function through its URL only: there AWS writes the
caller into the event. In a direct call the caller would write the event itself.
"""

from __future__ import annotations

import os
import re
from functools import cache
from typing import Any

import anyio

from agentic_reporting.agents.action.tickets_server import Asker, build_server, tickets_over
from agentic_reporting.core.store import StateStore, open_from_env
from forecasting.mcp_lambda import answer

WRITERS = "TICKETS_WRITERS"             # role names with commas between; empty: nobody opens a ticket
# https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_identifiers.html: a role's session
ROLE_SESSION = re.compile(r"arn:aws:sts::\d{12}:assumed-role/([\w+=,.@-]{1,64})/[\w+=,.@-]{2,64}", re.ASCII)


@cache
def _state() -> StateStore:
    """The state table, opened on the first call and kept while the worker is warm."""
    return open_from_env()


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Lambda entry point (function URL, IAM auth)."""
    return anyio.run(answer, event, build_server(tickets_over(_state()), asker_of(event)))


def asker_of(event: dict[str, Any]) -> Asker:
    """Who signed this call, and whether that role may open a ticket. No proper role: it may not."""
    signed = event
    for part in ("requestContext", "authorizer", "iam", "userArn"):
        signed = signed.get(part) if isinstance(signed, dict) else None
    session = ROLE_SESSION.fullmatch(signed) if isinstance(signed, str) else None
    if session is None:
        return Asker("unknown", may_write=False)
    role = session.group(1)
    writers = [name.strip() for name in os.environ.get(WRITERS, "").split(",")]
    return Asker(role, may_write=role in writers)
