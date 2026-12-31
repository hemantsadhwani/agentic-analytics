"""``create_app`` joins the routes into one FastAPI app; ``app`` is the one uvicorn runs."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Receive, Scope, Send

from agentic_reporting.api.service.agui_protocol import RunAgentInput
from agentic_reporting.api.service.contract import ERRORS
from agentic_reporting.api.service.edge import Edge
from agentic_reporting.api.service.middleware import AccessLog, Guard
from agentic_reporting.api.service.replies import bad_input, http_error
from agentic_reporting.core import switches
from agentic_reporting.core.tokens import TokenVerifier, verifier_from_env


def create_app(get_app: Callable[[], Any] | None = None, get_web: Callable[[], Any] | None = None,
               verifier: TokenVerifier | None | str = "env",
               get_reviews: Callable[[], Any] | None = None) -> FastAPI:
    """Build the service. The arguments exist for tests; in a deployment they default to the
    cloud chat app (``cloud_api``), the web gate (``web_api``), the env verifier and the
    forecast reviews from the environment (``demand_review.from_env``: None while it is off)."""
    from agentic_reporting.api import service  # its text is the description in /docs
    from agentic_reporting.api.routes import chat, me, ops, reviews, tower  # they import this package
    api = FastAPI(title="sales-control-tower agent service", version="1.0",
                  summary="Sales Control Tower: agents explain each change in sales; a person approves.",
                  description=service.__doc__.split("\n\n", 1)[1] if service.__doc__ else None,
                  responses=ERRORS)
    api.state.edge = Edge(get_app=get_app or _cloud_app(), get_web=get_web or _web_gate(),
                          verifier=verifier_from_env() if verifier == "env" else verifier,
                          get_reviews=get_reviews or _reviews_from_env(),
                          core=ThreadPoolExecutor(max_workers=1, thread_name_prefix="chat-core"))
    api.add_middleware(Guard)
    api.add_middleware(AccessLog)
    api.add_exception_handler(RequestValidationError, bad_input)
    api.add_exception_handler(StarletteHTTPException, http_error)
    for router in (ops.router, chat.router(agui_installed=bool(RunAgentInput)), me.router, reviews.router):
        api.include_router(router)                    # /docs lists them in this order
    api.include_router(tower.router)
    if switches.long_investigations():                # off: not even loaded (ADR-0049)
        from agentic_reporting.api.routes import long
        api.include_router(long.router)
    return api


def _cloud_app() -> Callable[[], Any]:
    """The deployed chat app's getter (``cloud_api``)."""
    from agentic_reporting.api import cloud_api
    return cloud_api._app


def _web_gate() -> Callable[[], Any]:
    """The deployed web gate's getter (``web_api``)."""
    from agentic_reporting.api import web_api
    return web_api._web


def _reviews_from_env() -> Callable[[], Any]:
    """The forecast reviews' getter: None while the feature is off (``demand_review``)."""
    from agentic_reporting.core import demand_review
    return demand_review.from_env


class _LazyApp:
    """``app`` for uvicorn, built on first request, so importing this module stays cheap."""

    def __init__(self) -> None:
        self._app: FastAPI | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self._app is None:
            self._app = create_app()
        await self._app(scope, receive, send)


app = _LazyApp()
