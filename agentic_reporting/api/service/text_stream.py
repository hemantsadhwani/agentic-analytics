"""The public chat as server-sent events: accepted, keep-alives, then the checked answer."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from agentic_reporting.api.demo_api import MAX_QUESTION
from agentic_reporting.api.service.edge import Edge
from agentic_reporting.api.service.replies import KEEPALIVE_S, flush_traces, sse


async def answer_events(edge: Edge, payload: dict[str, Any]) -> AsyncIterator[str]:
    """``accepted``, a keep-alive comment while the core works, then the answer (or the
    error) in one event."""
    yield sse("accepted", {"question": payload["question"][:MAX_QUESTION]})
    work = asyncio.ensure_future(edge.on_core(lambda: edge.get_app().ask(payload)))
    while True:
        done, _ = await asyncio.wait({work}, timeout=KEEPALIVE_S)
        if done:
            break
        yield ": working\n\n"
    code, body = work.result()
    flush_traces()
    yield sse("answer" if code == 200 else "error", {"http_status": code, **body})
