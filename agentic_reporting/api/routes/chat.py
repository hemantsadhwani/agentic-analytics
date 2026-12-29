"""Every chat turn: the public chat (``/api/ask``, its stream, AG-UI) and your own chat behind
the web gate (ADR-0025). Who you are comes from the token, checked here, on every runtime.

An investigation (ADR-0035) starts only from the two AG-UI routes: only they set the internal
``"investigate": True``; the core still decides. The buffered routes' request models drop any
such field.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response, StreamingResponse

from agentic_reporting.agents.sales_chat.blocks import (
    AnswerState,
    blocks_from_answer,
    blocks_from_investigation,
)
from agentic_reporting.api.service import (
    AGUI_MISSING,
    NO_USER_MESSAGE,
    AguiTurn,
    Answer,
    AskRequest,
    TurnRequest,
    agui_stream,
    answer_events,
    edge_of,
    flush_traces,
    forwarded_prop,
    last_user_text,
    reply,
    signed_in,
    wants_progress,
)
from agentic_reporting.core.identity import User

try:        # the AG-UI protocol's input model (ADR-0031), pinned in the [api] extra
    from ag_ui.core import RunAgentInput
except ImportError:   # a build without it: ``router`` registers the 503 routes instead
    RunAgentInput = None


def router(agui_installed: bool) -> APIRouter:
    """The chat routes, in the order /docs lists them. Without the AG-UI package its two routes
    answer 503."""
    routes = APIRouter()
    routes.add_api_route("/api/ask", ask, methods=["POST"], tags=["chat"],
                         summary="One question, one checked answer.",
                         responses={200: {"model": Answer}})
    routes.add_api_route("/api/ask/stream", ask_stream, methods=["POST"], tags=["chat"],
                         response_class=StreamingResponse,
                         summary="The same question as Server-Sent Events: accepted, keep-alives, "
                                 "the answer.")
    if agui_installed:
        routes.add_api_route("/api/agui", agui, methods=["POST"], tags=["chat"],
                             response_class=StreamingResponse,
                             summary="One question over AG-UI: real steps, then the checked answer as "
                                     "typed blocks.")
    else:
        routes.add_api_route("/api/agui", agui_missing, methods=["POST"], tags=["chat"],
                             summary="AG-UI is not installed in this build.")
    routes.add_api_route("/api/me/ask", me_ask, methods=["POST"], tags=["me"],
                         summary="A turn in your own chat, with follow-ups.")
    if agui_installed:
        routes.add_api_route("/api/me/agui", me_agui, methods=["POST"], tags=["me"],
                             response_class=StreamingResponse,
                             summary="A turn in your own chat over AG-UI. forwardedProps.thread continues "
                                     "one of your threads; without it a new thread starts.")
    else:
        routes.add_api_route("/api/me/agui", me_agui_missing, methods=["POST"], tags=["me"],
                             summary="AG-UI is not installed in this build.")
    return routes


# -- the public chat --

async def ask(req: AskRequest, request: Request) -> Response:
    edge = edge_of(request)
    code, body = await edge.on_core(lambda: edge.get_app().ask(req.model_dump(exclude_none=True)))
    flush_traces()
    return reply(code, body)


async def ask_stream(req: AskRequest, request: Request) -> StreamingResponse:
    payload = req.model_dump(exclude_none=True)
    return StreamingResponse(answer_events(edge_of(request), payload), media_type="text/event-stream",
                             headers={"cache-control": "no-store", "x-accel-buffering": "no"})


async def agui(inp: RunAgentInput, request: Request) -> Response:
    question = last_user_text(inp)
    if question is None:
        return reply(400, NO_USER_MESSAGE)
    # "investigate": only these two routes set it (ADR-0035); the core still decides.
    payload: dict[str, Any] = {"question": question, "investigate": True}
    if (metric := forwarded_prop(inp, "metric")) is not None:
        payload["metric"] = metric                 # the core checks it is a governed metric
    edge = edge_of(request)
    return agui_stream(edge, AguiTurn(inp, work=lambda: edge.get_app().ask(payload),
                                      to_state=blocks_from_answer, live_state=live_state(inp)))


async def agui_missing() -> Response:
    return reply(503, AGUI_MISSING)


# -- your own chat, behind the web gate (ADR-0025): same rules, token checked here --

async def me_ask(req: TurnRequest, request: Request,
                 who: tuple[User, Any] = Depends(signed_in)) -> Response:
    user, web = who
    edge = edge_of(request)
    code, body = await edge.on_core(lambda: web.ask(user, req.model_dump(exclude_none=True),
                                                    edge.get_app()))
    flush_traces()
    return reply(code, body)


async def me_agui(inp: RunAgentInput, request: Request,
                  who: tuple[User, Any] = Depends(signed_in)) -> Response:
    user, web = who
    message = last_user_text(inp)
    if message is None:
        return reply(400, NO_USER_MESSAGE)
    turn: dict[str, Any] = {"message": message, "investigate": True}   # see /api/agui
    if (thread := forwarded_prop(inp, "thread")) is not None:
        turn["thread"] = thread                    # the web gate checks it is yours
    # A working snapshot carries no thread: the turn is saved, and its thread known, at
    # the end; the final snapshot says it, as before.
    edge = edge_of(request)
    return agui_stream(edge, AguiTurn(inp, work=lambda: web.ask(user, turn, edge.get_app()),
                                      to_state=turn_blocks, live_state=live_state(inp)))


async def me_agui_missing(who: tuple[User, Any] = Depends(signed_in)) -> Response:
    return reply(503, AGUI_MISSING)


def live_state(inp: Any) -> Callable[[dict[str, Any]], AnswerState] | None:
    """The ``working`` snapshot builder when the page opted in to live progress, else None."""
    return blocks_from_investigation if wants_progress(inp) else None


def turn_blocks(body: dict[str, Any]) -> AnswerState:
    """A turn in your chat as blocks: its answer, and the thread it belongs to."""
    return blocks_from_answer(body["answer"], thread=body.get("thread"))
