"""The agent service: one FastAPI app, one Docker image, two runtimes (ADR-0029).

    uvicorn agentic_reporting.api.service:app --port 8080        # what the image runs
    python -m agentic_reporting.api.service --port 8080          # the same, fake model, offline

    GET  /healthz                         liveness: the process is up (builds nothing)
    GET  /api/health                      the chat core's health: model, today's budget
    GET  /api/ops                         the Operations view: last 24 hours of answers (ops.py)
    GET  /api/ops/trace/{key}             one answer's trace, names and numbers only
    POST /api/ask                         {"question", "metric"?}  -> the checked answer
    POST /api/ask/stream                  the same, as Server-Sent Events (progress, then answer)
    POST /api/agui                        AG-UI RunAgentInput -> steps, then the answer as typed blocks
    POST /api/me/ask                      {"message", "thread"?}   -> your turn (signed in)
    POST /api/me/agui                     the same turn over AG-UI (signed in)
    GET  /api/me/threads | /api/me/threads/{id} | /api/me/memory
    POST /api/reports/run                 {"skill"}  -> 202, a run is queued
    GET  /api/reports | /api/reports/{thread}
    POST /api/reports/{thread}/decision   {"decision", "note"?, "edits"?}
    GET  /api/reviews[?series_id&period]  forecast reviews by the demand-planning agent (ADR-0036)
    GET  /api/reviews/{id}                one review the sales assistant knows
    POST /api/me/reviews                  {"series_id", "period", "investigation_id"?, "again"?} -> 202
    GET  /api/me/reviews[?series_id&period] | /api/me/reviews/{id}    the same, with your flags
    POST /api/me/reviews/{id}/decision    {"decision": "approve"|"decline", "comment"?}
    GET  /docs, /openapi.json             the contract, generated from the models below

**One image, two runtimes.** The same container runs on Lambda (the AWS Lambda Web Adapter
turns each invocation into an HTTP request to uvicorn) and on ECS Fargate behind a load
balancer. Lambda suits spiky, low traffic: nothing runs, nothing is paid, while idle.
Fargate suits steady traffic and long requests: no 29-second gateway limit, and streaming.
The choice is a deployment setting, not a code change.

**What this file is.** The HTTP edge only: typed request models, the error contract, the
CloudFront secret, the token, and the route table. Every rule about questions, budgets,
threads, isolation and approvals stays where it was (``demo_api.Demo``, ``cloud_api.CloudApp``,
``web_api.Web``). The edge validates shape; the domain validates meaning.

**The chat core runs on one dedicated thread per process.** It holds SQLite handles (the
warehouse, the document index) that belong to the thread that opened them. Lambda never
runs two requests in one process, so this is the same model; on Fargate it scales with
processes and tasks, not threads. The event loop stays free for health checks and streams.

**Streaming sends progress, never tokens.** The number checker must read the whole answer
before anyone does. So the stream says "accepted", keeps the connection alive while the
agent works, then sends the checked answer in one piece.

**AG-UI (ADR-0031).** ``/api/agui`` and ``/api/me/agui`` take the protocol's ``RunAgentInput``
(the question is the last user message; ``forwardedProps.metric`` answers a clarifying
question, ``forwardedProps.thread`` continues one of your threads) and send ``RUN_STARTED``,
one ``STEP_STARTED``/``STEP_FINISHED`` pair per stage the chat core really ran (reported by
the core itself through ``progress``, as each stage starts and ends), then ONE
``STATE_SNAPSHOT`` holding the checked answer as typed blocks (``blocks.AnswerState``), then
``RUN_FINISHED``; or ``RUN_ERROR``. No ``TEXT_MESSAGE_CONTENT``: no words before the checker.

**Investigations (ADR-0035).** The two AG-UI routes, and only they, ask the core for a "why did it
change" investigation (the internal ``"investigate": True``; the buffered routes' request models
drop any such field). A page that sends ``forwardedProps.progress = "1"`` also gets live progress:
each task the investigation runs is a sub-agent (``SUBAGENT_STARTED``, then ``SUBAGENT_FINISHED``,
or ``SUBAGENT_ERROR`` when it failed), the steps inside a task carry its ``subagentRunId``, and
every state update is a ``STATE_SNAPSHOT`` with status ``working`` (the plan and the findings so
far, ``blocks.blocks_from_investigation``); the checked answer is still the last snapshot. Any
other client gets exactly the stream above. Every step and sub-agent that started is closed.

**Forecast reviews (ADR-0036).** The sales assistant is an A2A client of the demand-planning
agent, another team's agent at its own address (``demand_review``). These routes do HTTP and
state-store calls only, never the chat core: they run on FastAPI's thread pool (plain ``def``),
not on the core's one thread, because nothing they touch is tied to a thread (see
``demand_review``). ``DEMAND_ENABLED`` off: the reads say ``available: false`` and nothing is
called; the writes answer 503. Who may sign a review is the agent's rule: the service only
requires a sign-in and passes the agent's 403 through with its code.
"""

from __future__ import annotations

import argparse
import asyncio
import hmac
import json
import os
import sys
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Receive, Scope, Send

from agentic_reporting.agents.sales_chat.blocks import AnswerState
from agentic_reporting.api.demo_api import MAX_QUESTION, log
from agentic_reporting.core import progress, switches
from agentic_reporting.core.demand_review.views import Viewer
from agentic_reporting.core.identity import NotSignedIn, User, groups_from_claim, is_google, user_from_claims
from agentic_reporting.core.tokens import TokenVerifier, bearer, verifier_from_env

try:        # the AG-UI protocol's own event types and encoder (ADR-0031), pinned in the [api] extra
    from ag_ui.core import (
        RunAgentInput,
        RunErrorEvent,
        RunFinishedEvent,
        RunStartedEvent,
        StateSnapshotEvent,
        StepFinishedEvent,
        StepStartedEvent,
        SubagentErrorEvent,
        SubagentFinishedEvent,
        SubagentStartedEvent,
    )
    from ag_ui.encoder import EventEncoder
except ImportError:   # an image built without it: the two AG-UI routes answer 503, nothing else changes
    RunAgentInput = None

MAX_BODY = 4096          # the same cap the Lambda handlers had
KEEPALIVE_S = 5.0        # a comment line on the stream this often, so proxies keep it open


# --- the contract: request models ------------------------------------------------------------

class AskRequest(BaseModel):
    """A question for the public chat. Meaning (length after trimming, control characters,
    known metric) is checked by the chat core, which owns those rules."""
    model_config = ConfigDict(extra="ignore")
    question: str = Field(max_length=MAX_BODY, examples=["What were internet sales in Canada in 2013?"])
    metric: str | None = Field(default=None, max_length=64,
                               description="A governed metric name: the reply to a clarifying question.")


class TurnRequest(BaseModel):
    """One turn in YOUR chat. Who you are comes from the token, never from the body."""
    model_config = ConfigDict(extra="ignore")
    message: str = Field(max_length=MAX_BODY)
    thread: str | None = Field(default=None, max_length=128)


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    skill: str = Field(max_length=128, examples=["monthly-business-review"])


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    decision: str = Field(max_length=16, examples=["approve"])
    note: str = Field(default="", max_length=MAX_BODY)
    edits: dict[str, Any] | None = None


SERIES = r"^[^#\x00-\x1f\x7f]{1,120}$"      # a forecast series id: "total", "Bikes|Northwest"
PERIOD = r"^\d{4}-(0[1-9]|1[0-2])$"
REVIEW_ID = r"^[A-Za-z0-9_-]{1,64}$"


class ReviewOpenRequest(BaseModel):
    """Ask the demand-planning agent to review one forecast series for one month. A series and a
    month, nothing else: the agent reads its own numbers. Who asks comes from the token."""
    model_config = ConfigDict(extra="ignore")
    series_id: str = Field(pattern=SERIES, examples=["total"])
    period: str = Field(pattern=PERIOD, examples=["2013-06"])
    investigation_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.:-]{1,64}$",
                                         description="The investigation that found the miss.")
    again: bool = Field(default=False, description=(
        "Run the review again. False: a review of this month that is running, waiting or "
        "completed is returned as it is. True: only a running one is; the agent is asked for a "
        "new review, which replaces one that still waits for a demand planner."))


class ReviewDecisionRequest(BaseModel):
    """A demand planner's decision on a review that waits for one. The agent checks the
    planner group and that the signer is not the person who asked."""
    model_config = ConfigDict(extra="ignore")
    decision: Literal["approve", "decline"]
    comment: str = Field(default="", max_length=300)


class Person:
    """A signed-in person on the review routes: who, whether in the group ``demand-planner``,
    and the access token exactly as the service verified it (passed to the demand agent in one
    header, never kept, never logged)."""

    def __init__(self, token: str, claims: dict[str, Any], user: User) -> None:
        from agentic_reporting.core.demand_review.contract import PLANNER_GROUP
        self.token, self.user = token, user
        self.viewer = Viewer(user_id=user.user_id,
                             planner=PLANNER_GROUP in groups_from_claim(claims.get("cognito:groups")))

    def __repr__(self) -> str:             # never the token, even in a traceback
        return f"Person({self.user.user_id!r})"


class Answer(BaseModel):
    """The checked answer (documentation of the main fields; the body carries a few more)."""
    model_config = ConfigDict(extra="allow")
    status: str
    question: str
    text: str
    route: str
    sql: str | None = None
    columns: list[str] = []
    rows: list[list[Any]] = []
    rows_truncated: bool = False
    assumptions: list[str] = []
    citations: list[dict[str, str]] = []
    check: dict[str, Any] | None = None
    model: str | None = None
    cost_usd: float = 0.0


class Problem(BaseModel):
    """Every error has this shape."""
    error: str
    message: str | None = None


ERRORS: dict[int | str, dict[str, Any]] = {c: {"model": Problem} for c in (400, 401, 403, 413, 429, 503)}


# --- helpers -----------------------------------------------------------------------------------

NO_USER_MESSAGE = {"error": "bad_request", "message": "messages: send a user message."}
AGUI_MISSING = {"error": "not_set_up", "message": "AG-UI is not installed here."}


def reply(code: int, body: Any) -> Response:
    """JSON exactly as the Lambda handlers wrote it: same encoder, never cached."""
    return Response(content=json.dumps(body, default=str), status_code=code,
                    media_type="application/json", headers={"cache-control": "no-store"})


def sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def last_user_text(inp: Any) -> str | None:
    """The question in an AG-UI ``RunAgentInput``: the text of the last user message (its text
    parts joined). None when there is no user message. Its meaning is checked by the core."""
    for m in reversed(inp.messages or []):
        if getattr(m, "role", None) != "user":
            continue
        content = getattr(m, "content", "")
        if isinstance(content, str):
            return content
        return " ".join(p.text for p in content if getattr(p, "type", None) == "text")
    return None


def forwarded_prop(inp: Any, key: str) -> Any:
    """One of the AG-UI input's ``forwardedProps``, or None."""
    props = inp.forwarded_props
    return props.get(key) if isinstance(props, dict) else None


def flush_traces() -> None:
    from agentic_reporting.core import tracing
    tracing.flush()      # Lambda freezes after the response; send spans first


class Guard:
    """Pure ASGI middleware in front of every /api route: the CloudFront secret, then the body
    cap. Pure ASGI (not BaseHTTPMiddleware) so streams pass through untouched."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        secret = os.environ.get("ORIGIN_SECRET")
        if secret and not hmac.compare_digest(headers.get("x-origin-verify", "").encode(),
                                              secret.encode()):
            await reply(403, {"error": "forbidden"})(scope, receive, send)
            return
        if scope["method"] == "POST":
            length = headers.get("content-length")
            if length is None or not length.isdigit():
                await reply(411, {"error": "length_required",
                                  "message": "Send a JSON body with a length."})(scope, receive, send)
                return
            if int(length) > MAX_BODY:
                too_large = {"error": "too_large", "message": "Request too large."}
                await reply(413, too_large)(scope, receive, send)
                return
        await self.app(scope, receive, send)


class AccessLog:
    """One JSON line per request: id, method, path, status, latency. No IP, no body, no token."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] == "/healthz":
            await self.app(scope, receive, send)
            return
        rid, t0, status = uuid.uuid4().hex[:12], time.perf_counter(), {"code": 500}

        async def send_logged(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                message.setdefault("headers", []).append((b"x-request-id", rid.encode()))
            await send(message)

        try:
            await self.app(scope, receive, send_logged)
        finally:
            log({"event": "http", "id": rid, "method": scope["method"], "path": scope["path"],
                 "status": status["code"], "latency_ms": int((time.perf_counter() - t0) * 1000)})


# --- what every route shares, and who you are --------------------------------------------------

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


def verified(request: Request) -> tuple[str, dict[str, Any], User]:
    """The bearer token, its verified claims and the user, or 401."""
    token = bearer(request.headers.get("authorization"))
    verifier = edge_of(request).verifier
    try:
        if verifier is None:
            raise NotSignedIn("sign-in is not set up here")
        claims = verifier.verify(token)
        user = user_from_claims(claims)
    except NotSignedIn as e:
        raise StarletteHTTPException(401, f"Please sign in ({e}).") from e
    return str(token), claims, user


def signed_in(request: Request) -> tuple[User, Any]:
    """The signed-in user and the web gate, or 401 (no valid token) or 503 (no web gate here)."""
    token, claims, user = verified(request)
    web = edge_of(request).get_web()
    if web is None:
        raise StarletteHTTPException(503, "Sign-in is not set up here.")
    if is_google(claims):          # a first name, never the e-mail (names.py, ADR-0028)
        from agentic_reporting.core.names import with_first_name
        user = with_first_name(user, web.store, token, web.userinfo, now=web.clock())
    return user, web


def person(request: Request) -> Person:
    """The signed-in person on the review routes, or 401."""
    return Person(*verified(request))


async def bad_input(_: Request, exc: RequestValidationError) -> Response:
    """A request that fails its model: 400 with the first problem, where it is and what."""
    first = exc.errors()[0] if exc.errors() else {}
    where = ".".join(str(x) for x in first.get("loc", ())[1:]) or "body"
    return reply(400, {"error": "bad_request", "message": f"{where}: {first.get('msg', 'invalid')}"})


async def http_error(_: Request, exc: StarletteHTTPException) -> Response:
    """Every HTTP error in the one error shape; a wrong method is a 404, as an unknown path is."""
    names = {404: "not_found", 405: "not_found", 401: "not_signed_in", 503: "not_set_up"}
    code = 404 if exc.status_code == 405 else exc.status_code
    body = {"error": names.get(exc.status_code, "error")}
    if exc.detail and code not in (404,):
        body["message"] = str(exc.detail)
    return reply(code, body)


# --- the public chat as Server-Sent Events -----------------------------------------------------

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


# --- AG-UI progress: what the chat core reports, as protocol events ----------------------------

def wants_progress(inp: Any) -> bool:
    """The page opted in to live investigation progress: ``forwardedProps.progress = "1"``."""
    return forwarded_prop(inp, "progress") in ("1", 1, True)


class StreamProgress:
    """Turns the core's progress items into AG-UI events, on the event loop, one item at a time.

    Items (put on the queue by the callbacks, from any thread, in the order each thread sent them):
    ``("stage", "started" | "finished", name, task_id | None)`` and ``("update", kind, data)``.

    * ``live`` False (the page did not opt in): stages become untagged ``STEP_*`` pairs, exactly as
      before; updates are ignored (none are sent: the stream sets no update callback then).
    * ``live`` True: ``task_started`` / ``task_finished`` become ``SUBAGENT_STARTED`` and
      ``SUBAGENT_FINISHED`` (``SUBAGENT_ERROR`` when ``ok`` is false); a stage inside a task carries
      that task's ``subagentRunId``; an ``investigation`` update becomes a ``STATE_SNAPSHOT`` built
      by ``snapshot`` (a snapshot that fails to build is skipped and logged, never fatal).

    **Everything that starts is closed.** A task that passes its time limit is closed by the core
    while one of its steps may still be open (its late events are dropped there), so a finished
    sub-agent closes its own open steps first, and ``close()`` ends whatever is still open when the
    core returns. A step of a sub-agent that already ended is dropped (it can only be a late one).
    """

    def __init__(self, run_id: str, live: bool = False,
                 snapshot: Callable[[dict[str, Any]], AnswerState] | None = None) -> None:
        self.run_id, self.live, self.snapshot = str(run_id), live, snapshot
        self.subagents: dict[str, tuple[str, str]] = {}     # task id -> (open sub-agent run id, label)
        self.starts: dict[str, int] = {}                     # task id -> times started
        self.steps: list[tuple[str | None, str]] = []        # open steps: (sub-agent run id, name)
        self.snapshots = 0

    @staticmethod
    def _step(started: bool, name: str, sub: str | None) -> Any:
        kw: dict[str, Any] = {"step_name": name}
        if sub is not None:
            kw["subagent_run_id"] = sub
        return StepStartedEvent(**kw) if started else StepFinishedEvent(**kw)

    def _close_steps(self, sub: str | None, everything: bool = False) -> list[Any]:
        out = []
        for i in range(len(self.steps) - 1, -1, -1):
            owner, name = self.steps[i]
            if everything or owner == sub:
                del self.steps[i]
                out.append(self._step(False, name, owner))
        return out

    def feed(self, item: tuple[Any, ...]) -> list[Any]:
        """The protocol events for one progress item: none for an item that changes nothing."""
        if item[0] == "stage":
            _, event, name, task = item
            return self._feed_stage(event, name, task)
        _, kind, data = item
        if not self.live or not isinstance(data, dict):
            return []
        if kind == "investigation":
            return self._feed_snapshot(data)
        return self._feed_task(kind, data)

    def _feed_stage(self, event: str, name: str, task: str | None) -> list[Any]:
        """A step started or finished; inside a live task it carries the task's sub-agent id."""
        sub = None
        if self.live and task is not None:
            if task not in self.subagents:
                return []                        # a late step of a task that already ended
            sub = self.subagents[task][0]
        if event == "started":
            self.steps.append((sub, name))
            return [self._step(True, name, sub)]
        for i in range(len(self.steps) - 1, -1, -1):
            if self.steps[i] == (sub, name):
                del self.steps[i]
                return [self._step(False, name, sub)]
        return []                                # nothing open by that name: nothing to close

    def _feed_snapshot(self, data: dict[str, Any]) -> list[Any]:
        """The investigation so far as a ``working`` snapshot; none when it fails to build."""
        if self.snapshot is None:
            return []
        try:
            state = self.snapshot(data)
        except Exception as e:  # noqa: BLE001  a progress snapshot never fails the run
            log({"event": "agui_snapshot_skipped", "error": type(e).__name__,
                 "message": str(e)[:200]})
            return []
        self.snapshots += 1
        return [StateSnapshotEvent(snapshot=state.model_dump())]

    def _feed_task(self, kind: str, data: dict[str, Any]) -> list[Any]:
        """A task started (a new sub-agent; one the same task left open is ended first) or
        finished."""
        task = str(data.get("task_id") or "")
        label = str(data.get("label") or data.get("agent") or "A task")
        if kind == "task_started" and task:
            out = self._end(task, ok=False, why="started again before it ended") \
                if task in self.subagents else []
            self.starts[task] = self.starts.get(task, 0) + 1
            n = self.starts[task]
            sub = f"{self.run_id}:{task}" + (f":{n}" if n > 1 else "")
            self.subagents[task] = (sub, label)
            return [*out, SubagentStartedEvent(subagent_run_id=sub,
                                               name=str(data.get("agent") or "agent"),
                                               description=label)]
        if kind == "task_finished" and task in self.subagents:
            return self._end(task, ok=bool(data.get("ok")))
        return []

    def _end(self, task: str, ok: bool, why: str = "did not finish") -> list[Any]:
        sub, label = self.subagents.pop(task)
        out = self._close_steps(sub)
        if ok:
            out.append(SubagentFinishedEvent(subagent_run_id=sub))
        else:
            out.append(SubagentErrorEvent(subagent_run_id=sub, message=f"{label} {why}.",
                                          code="task_failed"))
        return out

    def close(self) -> list[Any]:
        """End everything still open when the core returned: steps first, then sub-agents."""
        out: list[Any] = []
        for task in list(self.subagents):
            out += self._end(task, ok=False, why="ended without reporting an end")
        return out + self._close_steps(None, everything=True)


# --- AG-UI (ADR-0031): the same chat core, real steps, then the checked answer as blocks --------

@dataclass(frozen=True)
class AguiTurn:
    """One AG-UI run. ``work`` runs on the chat core's thread and returns (status, body);
    ``to_state`` turns a 200 body into blocks. ``live_state``: the page opted in to live
    progress (``wants_progress``) and this builds the ``working`` snapshots; None: no live
    progress."""
    inp: Any
    work: Callable[[], tuple[int, dict[str, Any]]]
    to_state: Callable[[dict[str, Any]], AnswerState]
    live_state: Callable[[dict[str, Any]], AnswerState] | None = None


class ProgressRelay:
    """The core's progress callbacks: each item crosses to the event loop's queue with
    ``call_soon_threadsafe``, from whichever thread sent it (an investigation reports from its
    task threads too: each thread's items keep their order)."""

    def __init__(self, loop: asyncio.AbstractEventLoop,
                 queue: asyncio.Queue[tuple[Any, ...] | None]) -> None:
        self.loop, self.queue = loop, queue

    def on_stage(self, event: str, name: str) -> None:   # the core's thread, or a task's thread
        self.loop.call_soon_threadsafe(self.queue.put_nowait,
                                       ("stage", event, name, progress.current_task()))

    def on_update(self, kind: str, data: dict[str, Any]) -> None:     # any thread of the run
        self.loop.call_soon_threadsafe(self.queue.put_nowait, ("update", kind, data))


def run_reported(turn: AguiTurn, relay: ProgressRelay) -> tuple[int, dict[str, Any]]:
    """The turn's work with the relay listening: to stages always, to updates only when live."""
    live = turn.live_state is not None
    with progress.reporting(relay.on_stage), progress.updates(relay.on_update if live else None):
        return turn.work()


def agui_stream(edge: Edge, turn: AguiTurn) -> StreamingResponse:
    """``turn.work`` runs on the chat core's thread with a progress callback set; each stage the
    core reports crosses to the event loop (``ProgressRelay``). The answer is turned into blocks
    only after the core returned it, checked.

    With ``turn.live_state`` the core's task events and state updates are also sent, as
    sub-agent events and ``working`` snapshots built by it (``StreamProgress``). None: today's
    stream exactly."""
    encoder = EventEncoder()
    return StreamingResponse(agui_events(edge, turn, encoder), media_type=encoder.get_content_type(),
                             headers={"cache-control": "no-store", "x-accel-buffering": "no"})


async def agui_events(edge: Edge, turn: AguiTurn, encoder: Any) -> AsyncIterator[str]:
    """``RUN_STARTED``, the core's progress as it happens, then the checked answer or one
    ``RUN_ERROR``."""
    queue: asyncio.Queue[tuple[Any, ...] | None] = asyncio.Queue()
    relay = ProgressRelay(asyncio.get_running_loop(), queue)
    tracker = StreamProgress(turn.inp.run_id, live=turn.live_state is not None, snapshot=turn.live_state)
    yield encoder.encode(RunStartedEvent(thread_id=turn.inp.thread_id, run_id=turn.inp.run_id))
    job = asyncio.ensure_future(edge.on_core(run_reported, turn, relay))
    # Scheduled after every event the run's threads sent before the core returned (the
    # task threads are joined first; same loop, FIFO), so it comes last. A late thread's
    # event after it is dropped; StreamProgress closes what it left open.
    job.add_done_callback(lambda _: queue.put_nowait(None))
    async for line in progress_lines(queue, tracker, encoder):
        yield line
    for event in tracker.close():
        yield encoder.encode(event)
    for line in answer_lines(job, turn, encoder):
        yield line


async def progress_lines(queue: asyncio.Queue[tuple[Any, ...] | None], tracker: StreamProgress,
                         encoder: Any) -> AsyncIterator[str]:
    """Each progress item as protocol events as it arrives, and a keep-alive comment while the
    core works; ends at the None put on the queue when the core returned."""
    while True:
        try:
            item = await asyncio.wait_for(queue.get(), timeout=KEEPALIVE_S)
        except TimeoutError:
            yield ": working\n\n"
            continue
        if item is None:
            return
        for event in tracker.feed(item):
            yield encoder.encode(event)


def answer_lines(job: asyncio.Future[Any], turn: AguiTurn, encoder: Any) -> Iterator[str]:
    """The run's last events: the checked answer as one ``STATE_SNAPSHOT`` and ``RUN_FINISHED``,
    or one ``RUN_ERROR`` (a failure, or the core's own refusal: paused, bad input, budget)."""
    try:
        code, body = job.result()
        state = turn.to_state(body) if code == 200 else None
    except Exception as e:  # noqa: BLE001  one plain error event; details go to the log
        log({"event": "agui_failed", "error": type(e).__name__, "message": str(e)[:200]})
        yield encoder.encode(RunErrorEvent(message="The assistant could not answer this.",
                                           code="internal"))
        return
    finally:
        flush_traces()
    if state is None:              # the core's own refusal: paused, bad input, budget
        yield encoder.encode(RunErrorEvent(message=str(body.get("message") or body.get("error")),
                                           code=str(body.get("error") or code)))
        return
    yield encoder.encode(StateSnapshotEvent(snapshot=state.model_dump()))
    yield encoder.encode(RunFinishedEvent(thread_id=turn.inp.thread_id, run_id=turn.inp.run_id))


# --- the app -----------------------------------------------------------------------------------

def create_app(get_app: Callable[[], Any] | None = None, get_web: Callable[[], Any] | None = None,
               verifier: TokenVerifier | None | str = "env",
               get_reviews: Callable[[], Any] | None = None) -> FastAPI:
    """Build the service. The arguments exist for tests; in a deployment they default to the
    cloud chat app (``cloud_api``), the web gate (``web_api``), the env verifier and the
    forecast reviews from the environment (``demand_review.from_env``: None while it is off)."""
    from agentic_reporting.api.routes import chat, me, ops, reviews  # they import this module
    api = FastAPI(title="agentic-analytics agent service", version="1.0",
                  summary="A sales assistant: checked answers, forecasts, reports with a human gate.",
                  description=__doc__.split("\n\n", 1)[1] if __doc__ else None,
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


def main(argv: list[str] | None = None) -> int:
    """Run the service locally on the fake model (no AWS): ``python -m agentic_reporting.api.service``."""
    ap = argparse.ArgumentParser(description=main.__doc__)
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--provider", default=os.environ.get("LLM_PROVIDER", "fake"))
    args = ap.parse_args(argv)
    os.environ.setdefault("DEMO_ENABLED", "true")
    os.environ["LLM_PROVIDER"] = args.provider
    os.environ.setdefault("EMBEDDER", "fake" if args.provider == "fake" else "titan")
    import uvicorn
    uvicorn.run("agentic_reporting.api.service:app", host="127.0.0.1", port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
