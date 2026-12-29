"""What every route shares, one per app: the chat app, the web gate, the reviews, the core's thread."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from fastapi import Request

from agentic_reporting.core.tokens import TokenVerifier


@dataclass(frozen=True)
class Edge:
    """What the routes share, one per app (``request.app.state.edge``): the chat app, the web
    gate and the forecast reviews (each a getter: built on first use), the token verifier
    (None: sign-in is not set up here), and the chat core's one thread."""
    get_app: Callable[[], Any]
    get_web: Callable[[], Any]
    verifier: TokenVerifier | None
    get_reviews: Callable[[], Any]
    core: ThreadPoolExecutor

    async def on_core(self, fn: Callable[..., Any], *args: Any) -> Any:
        """Run ``fn`` on the chat core's own thread (it builds the app there on first use)."""
        return await asyncio.get_running_loop().run_in_executor(self.core, lambda: fn(*args))


def edge_of(request: Request) -> Edge:
    """The ``Edge`` of the app serving this request."""
    return request.app.state.edge
