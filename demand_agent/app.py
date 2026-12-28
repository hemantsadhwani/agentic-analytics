"""The A2A app: the SDK's own routes and handler, our executor, our store, our front door.

    app = build_app(Deps(...))          # an ASGI app: uvicorn, or one Lambda event at a time

Routes (both A2A 1.0 bindings, both at the agent's base URL, as the card says):

* ``GET /.well-known/agent-card.json``  the card, public, cached five minutes;
* ``POST /``                            JSON-RPC (the conformance kit posts to ``<url>/``);
* HTTP+JSON: ``POST /message:send``, ``GET /tasks/{id}``, ``GET /tasks``,
  ``POST /tasks/{id}:cancel`` (the SDK's REST routes; the door refuses the rest).

A Starlette app, not FastAPI: the routes are the SDK's own, and the front door must load fast.
``validate_input_modes`` makes the SDK refuse a part whose media type the card does not take.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from a2a.server.agent_execution import AgentExecutor
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes, create_rest_routes
from starlette.applications import Starlette

from demand_agent.card import BASE_URL, BINDINGS, CARD_CACHE, build_card, card_modifier
from demand_agent.door import RPC_PATH, Door, Signin
from demand_agent.executor import (
    Dispatch,
    ReviewContextBuilder,
    ReviewExecutor,
    ReviewRequestHandler,
)
from demand_agent.parts import metadata
from demand_agent.taskstore import ReviewStore

ASGI = Callable[..., Any]


class _ExpectedReplacement(logging.Filter):
    """The executor stores a new review itself before the SDK sees it (so the worker can never
    start on a missing task), and the SDK then logs, at ERROR, that it kept the stored task.
    That is the design working, not an error: drop exactly that line, keep every other."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "Ignoring task replacement" not in record.getMessage()


logging.getLogger("a2a.server.agent_execution.active_task").addFilter(_ExpectedReplacement())


@dataclass
class Deps:
    store: ReviewStore
    dispatch: Dispatch
    signin: Signin | None              # None only in conformance mode (never in the cloud)
    token_url: str
    resource: str
    daily_cap: int = 40
    bindings: tuple[str, ...] = BINDINGS    # what the card offers: fewer when the host passes fewer
    extra: dict[str, Any] = field(default_factory=dict)


def requested_by(store: ReviewStore) -> Callable[[str], str | None]:
    def read(task_id: str) -> str | None:
        task = store.load(task_id)
        return metadata(task).get("requestedBy") if task is not None else None
    return read


def build_app(deps: Deps, *, executor: AgentExecutor | None = None,
              outer: Callable[[ASGI], ASGI] | None = None, check_decisions: bool = True) -> ASGI:
    """The whole agent as one ASGI app. ``outer`` replaces the front door (conformance mode
    only); without it the door is always there and needs ``deps.signin``."""
    card = build_card(BASE_URL.get(), deps.token_url, deps.resource, deps.bindings)
    handler = ReviewRequestHandler(
        agent_executor=executor or ReviewExecutor(deps.store, deps.dispatch, deps.daily_cap),
        task_store=deps.store, agent_card=card, validate_input_modes=True, store=deps.store,
        check_decisions=check_decisions)
    ctx = ReviewContextBuilder()
    routes = [*create_agent_card_routes(card, card_modifier=card_modifier(deps.token_url,
                                                                          deps.resource,
                                                                          deps.bindings),
                                        cache_control=CARD_CACHE),
              *create_jsonrpc_routes(handler, rpc_url=RPC_PATH, context_builder=ctx),
              *create_rest_routes(handler, context_builder=ctx)]
    app = Starlette(routes=routes)
    if outer is not None:
        return outer(app)
    if deps.signin is None:
        raise RuntimeError("the demand agent has no sign-in configured; it will not start")
    return Door(app, deps.signin, requested_by(deps.store))
