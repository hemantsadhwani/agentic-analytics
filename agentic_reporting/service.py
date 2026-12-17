"""The agent service: one FastAPI app, one Docker image, two runtimes (ADR-0029).

    uvicorn agentic_reporting.service:app --port 8080        # what the image runs
    python -m agentic_reporting.service --port 8080          # the same, fake model, offline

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
import re
import sys
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Literal

from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Receive, Scope, Send

from agentic_reporting import progress
from agentic_reporting.blocks import AnswerState, blocks_from_answer, blocks_from_investigation
from agentic_reporting.demand_review.views import ReviewEnvelope, ReviewList, Viewer
from agentic_reporting.demo_api import MAX_QUESTION, log
from agentic_reporting.identity import NotSignedIn, User, groups_from_claim, is_google, user_from_claims
from agentic_reporting.tokens import TokenVerifier, bearer, verifier_from_env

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
WEB_PREFIXES = ("/api/me/", "/api/reports")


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
        from agentic_reporting.demand_review.contract import PLANNER_GROUP
        self.token, self.user = token, user
        self.viewer = Viewer(user_id=user.user_id,
                             planner=PLANNER_GROUP in groups_from_claim(claims.get("cognito:groups")))

    def __repr__(self) -> str:             # never the token, even in a traceback
        return f"Person({self.user.user_id!r})"


def _series_q() -> Any:
    return Query(default=None, pattern=SERIES, examples=["total"])


def _period_q() -> Any:
    return Query(default=None, pattern=PERIOD, examples=["2013-06"])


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


def _forwarded(inp: Any, key: str) -> Any:
    props = inp.forwarded_props
    return props.get(key) if isinstance(props, dict) else None


def _flush_traces() -> None:
    from agentic_reporting import tracing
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


# --- AG-UI progress: what the chat core reports, as protocol events ----------------------------

def wants_progress(inp: Any) -> bool:
    """The page opted in to live investigation progress: ``forwardedProps.progress = "1"``."""
    return _forwarded(inp, "progress") in ("1", 1, True)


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
        if item[0] == "stage":
            _, event, name, task = item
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
        _, kind, data = item
        if not self.live or not isinstance(data, dict):
            return []
        if kind == "investigation":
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
        task = str(data.get("task_id") or "")
        label = str(data.get("label") or data.get("agent") or "A task")
        if kind == "task_started" and task:
            out = self._end(task, ok=False, why="started again before it ended") \
                if task in self.subagents else []
            n = self.starts[task] = self.starts.get(task, 0) + 1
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


# --- the app -----------------------------------------------------------------------------------

def create_app(get_app: Callable[[], Any] | None = None, get_web: Callable[[], Any] | None = None,
               verifier: TokenVerifier | None | str = "env",
               get_reviews: Callable[[], Any] | None = None) -> FastAPI:
    """Build the service. The arguments exist for tests; in a deployment they default to the
    cloud chat app (``cloud_api``), the web gate (``web_api``), the env verifier and the
    forecast reviews from the environment (``demand_review.from_env``: None while it is off)."""
    if get_reviews is None:
        from agentic_reporting import demand_review
        get_reviews = demand_review.from_env
    if get_app is None:
        from agentic_reporting import cloud_api
        get_app = cloud_api._app
    if get_web is None:
        from agentic_reporting import web_api
        get_web = web_api._web
    if verifier == "env":
        verifier = verifier_from_env()
    core = ThreadPoolExecutor(max_workers=1, thread_name_prefix="chat-core")

    async def on_core(fn: Callable[..., Any], *args: Any) -> Any:
        """Run ``fn`` on the chat core's own thread (it builds the app there on first use)."""
        return await asyncio.get_running_loop().run_in_executor(core, lambda: fn(*args))

    api = FastAPI(title="agentic-analytics agent service", version="1.0",
                  summary="A sales assistant: checked answers, forecasts, reports with a human gate.",
                  description=__doc__.split("\n\n", 1)[1] if __doc__ else None,
                  responses=ERRORS)
    api.add_middleware(Guard)
    api.add_middleware(AccessLog)

    @api.exception_handler(RequestValidationError)
    async def bad_input(_: Request, exc: RequestValidationError) -> Response:
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(x) for x in first.get("loc", ())[1:]) or "body"
        return reply(400, {"error": "bad_request", "message": f"{where}: {first.get('msg', 'invalid')}"})

    @api.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException) -> Response:
        names = {404: "not_found", 405: "not_found", 401: "not_signed_in", 503: "not_set_up"}
        code = 404 if exc.status_code == 405 else exc.status_code
        body = {"error": names.get(exc.status_code, "error")}
        if exc.detail and code not in (404,):
            body["message"] = str(exc.detail)
        return reply(code, body)

    # -- who you are: the token, verified here, on every runtime --

    def verified(request: Request) -> tuple[str, dict[str, Any], User]:
        """The bearer token, its verified claims and the user, or 401."""
        token = bearer(request.headers.get("authorization"))
        try:
            if verifier is None:
                raise NotSignedIn("sign-in is not set up here")
            claims = verifier.verify(token)
            user = user_from_claims(claims)
        except NotSignedIn as e:
            raise StarletteHTTPException(401, f"Please sign in ({e}).") from e
        return str(token), claims, user

    def signed_in(request: Request) -> tuple[User, Any]:
        token, claims, user = verified(request)
        web = get_web()
        if web is None:
            raise StarletteHTTPException(503, "Sign-in is not set up here.")
        if is_google(claims):          # a first name, never the e-mail (names.py, ADR-0028)
            from agentic_reporting.names import with_first_name
            user = with_first_name(user, web.store, token, web.userinfo, now=web.clock())
        return user, web

    # -- liveness and health --

    @api.get("/healthz", tags=["ops"], summary="Liveness: the process answers. Builds nothing.")
    async def healthz() -> dict[str, Any]:
        return {"ok": True}

    @api.get("/api/health", tags=["ops"], summary="The chat core: model and today's budget.")
    async def health() -> Response:
        code, body = await on_core(lambda: get_app().health())
        if isinstance(body, dict):              # no network call: card_ok is None until first use
            from agentic_reporting import demand_review
            body["demand"] = demand_review.health(get_reviews())
        return reply(code, body)

    # -- the public Operations view (ops.py): numbers and step names, never text or users --

    @api.get("/api/ops", tags=["ops"],
             summary="The last 24 hours of answers: counts, time, model cost, slowest and newest.")
    async def ops() -> Response:
        code, body = await on_core(lambda: get_app().ops())
        return reply(code, body)

    @api.get("/api/ops/trace/{key}", tags=["ops"],
             summary="One answer's trace as a tree: names, times, tokens and cost only.")
    async def ops_trace(key: str) -> Response:
        code, body = await on_core(lambda: get_app().ops_trace(key))
        return reply(code, body)

    # -- the public chat --

    @api.post("/api/ask", tags=["chat"], summary="One question, one checked answer.",
              responses={200: {"model": Answer}})
    async def ask(req: AskRequest) -> Response:
        code, body = await on_core(lambda: get_app().ask(req.model_dump(exclude_none=True)))
        _flush_traces()
        return reply(code, body)

    @api.post("/api/ask/stream", tags=["chat"], response_class=StreamingResponse,
              summary="The same question as Server-Sent Events: accepted, keep-alives, the answer.")
    async def ask_stream(req: AskRequest) -> StreamingResponse:
        payload = req.model_dump(exclude_none=True)

        async def events():
            yield sse("accepted", {"question": payload["question"][:MAX_QUESTION]})
            work = asyncio.ensure_future(on_core(lambda: get_app().ask(payload)))
            while True:
                done, _ = await asyncio.wait({work}, timeout=KEEPALIVE_S)
                if done:
                    break
                yield ": working\n\n"
            code, body = work.result()
            _flush_traces()
            yield sse("answer" if code == 200 else "error", {"http_status": code, **body})

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"cache-control": "no-store", "x-accel-buffering": "no"})

    # -- AG-UI (ADR-0031): the same chat core, real steps, then the checked answer as blocks --

    def agui_stream(inp: Any, work: Callable[[], tuple[int, dict[str, Any]]],
                    to_state: Callable[[dict[str, Any]], AnswerState],
                    live_state: Callable[[dict[str, Any]], AnswerState] | None = None
                    ) -> StreamingResponse:
        """``work`` runs on the chat core's thread with a progress callback set; each stage the
        core reports crosses to the event loop with ``call_soon_threadsafe`` (an investigation
        reports from its task threads too: each thread's events keep their order). The answer
        is turned into blocks only after the core returned it, checked.

        ``live_state``: the page opted in to live progress (``wants_progress``); the core's
        task events and state updates are then sent as sub-agent events and ``working``
        snapshots built by it (``StreamProgress``). None: today's stream exactly."""
        enc = EventEncoder()
        live = live_state is not None

        async def events():
            loop = asyncio.get_running_loop()
            queue: asyncio.Queue[tuple[Any, ...] | None] = asyncio.Queue()
            tracker = StreamProgress(inp.run_id, live=live, snapshot=live_state)

            def on_stage(event: str, name: str) -> None:   # the core's thread, or a task's thread
                loop.call_soon_threadsafe(queue.put_nowait,
                                          ("stage", event, name, progress.current_task()))

            def on_update(kind: str, data: dict[str, Any]) -> None:     # any thread of the run
                loop.call_soon_threadsafe(queue.put_nowait, ("update", kind, data))

            def run() -> tuple[int, dict[str, Any]]:
                with progress.reporting(on_stage), progress.updates(on_update if live else None):
                    return work()

            yield enc.encode(RunStartedEvent(thread_id=inp.thread_id, run_id=inp.run_id))
            job = asyncio.ensure_future(on_core(run))
            # Scheduled after every event the run's threads sent before the core returned (the
            # task threads are joined first; same loop, FIFO), so it comes last. A late thread's
            # event after it is dropped; StreamProgress closes what it left open.
            job.add_done_callback(lambda _: queue.put_nowait(None))
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=KEEPALIVE_S)
                except TimeoutError:
                    yield ": working\n\n"
                    continue
                if item is None:
                    break
                for ev in tracker.feed(item):
                    yield enc.encode(ev)
            for ev in tracker.close():
                yield enc.encode(ev)
            try:
                code, body = job.result()
                state = to_state(body) if code == 200 else None
            except Exception as e:  # noqa: BLE001  one plain error event; details go to the log
                log({"event": "agui_failed", "error": type(e).__name__, "message": str(e)[:200]})
                yield enc.encode(RunErrorEvent(message="The assistant could not answer this.",
                                               code="internal"))
                return
            finally:
                _flush_traces()
            if state is None:              # the core's own refusal: paused, bad input, budget
                yield enc.encode(RunErrorEvent(message=str(body.get("message") or body.get("error")),
                                               code=str(body.get("error") or code)))
                return
            yield enc.encode(StateSnapshotEvent(snapshot=state.model_dump()))
            yield enc.encode(RunFinishedEvent(thread_id=inp.thread_id, run_id=inp.run_id))

        return StreamingResponse(events(), media_type=enc.get_content_type(),
                                 headers={"cache-control": "no-store", "x-accel-buffering": "no"})

    no_user_message = {"error": "bad_request", "message": "messages: send a user message."}

    if RunAgentInput is not None:
        @api.post("/api/agui", tags=["chat"], response_class=StreamingResponse,
                  summary="One question over AG-UI: real steps, then the checked answer as typed blocks.")
        async def agui(inp: RunAgentInput) -> Response:
            question = last_user_text(inp)
            if question is None:
                return reply(400, no_user_message)
            # "investigate": only these two routes set it (ADR-0035); the core still decides.
            payload: dict[str, Any] = {"question": question, "investigate": True}
            if (metric := _forwarded(inp, "metric")) is not None:
                payload["metric"] = metric                 # the core checks it is a governed metric
            live = (lambda d: blocks_from_investigation(d)) if wants_progress(inp) else None
            return agui_stream(inp, lambda: get_app().ask(payload), blocks_from_answer, live)
    else:
        @api.post("/api/agui", tags=["chat"], summary="AG-UI is not installed in this build.")
        async def agui_missing() -> Response:
            return reply(503, {"error": "not_set_up", "message": "AG-UI is not installed here."})

    # -- the signed-in web gate (ADR-0025): same routes, same rules, token checked here --

    @api.post("/api/me/ask", tags=["me"], summary="A turn in your own chat, with follow-ups.")
    async def me_ask(req: TurnRequest, who: tuple[User, Any] = Depends(signed_in)) -> Response:
        user, web = who
        code, body = await on_core(lambda: web.ask(user, req.model_dump(exclude_none=True), get_app()))
        _flush_traces()
        return reply(code, body)

    if RunAgentInput is not None:
        @api.post("/api/me/agui", tags=["me"], response_class=StreamingResponse,
                  summary="A turn in your own chat over AG-UI. forwardedProps.thread continues "
                          "one of your threads; without it a new thread starts.")
        async def me_agui(inp: RunAgentInput, who: tuple[User, Any] = Depends(signed_in)) -> Response:
            user, web = who
            message = last_user_text(inp)
            if message is None:
                return reply(400, no_user_message)
            turn: dict[str, Any] = {"message": message, "investigate": True}   # see /api/agui
            if (thread := _forwarded(inp, "thread")) is not None:
                turn["thread"] = thread                    # the web gate checks it is yours
            # A working snapshot carries no thread: the turn is saved, and its thread known, at
            # the end; the final snapshot says it, as before.
            live = (lambda d: blocks_from_investigation(d)) if wants_progress(inp) else None
            return agui_stream(inp, lambda: web.ask(user, turn, get_app()),
                               lambda b: blocks_from_answer(b["answer"], thread=b.get("thread")),
                               live)
    else:
        @api.post("/api/me/agui", tags=["me"], summary="AG-UI is not installed in this build.")
        async def me_agui_missing(who: tuple[User, Any] = Depends(signed_in)) -> Response:
            return reply(503, {"error": "not_set_up", "message": "AG-UI is not installed here."})

    @api.get("/api/me/threads", tags=["me"], summary="Your threads, newest first.")
    def me_threads(who: tuple[User, Any] = Depends(signed_in)) -> Response:
        return reply(*who[1].threads(who[0]))

    @api.get("/api/me/threads/{thread}", tags=["me"], summary="One of your threads, turn by turn.")
    def me_thread(thread: str, who: tuple[User, Any] = Depends(signed_in)) -> Response:
        return reply(*who[1].thread(who[0], thread))

    @api.get("/api/me/memory", tags=["me"], summary="What is remembered for you.")
    def me_memory(who: tuple[User, Any] = Depends(signed_in)) -> Response:
        return reply(*who[1].memory(who[0]))

    @api.post("/api/reports/run", tags=["reports"], status_code=202,
              summary="Queue a report run. It pauses at the human gate.")
    def report_run(req: RunRequest, who: tuple[User, Any] = Depends(signed_in)) -> Response:
        return reply(*who[1].run(who[0], req.model_dump()))

    @api.get("/api/reports", tags=["reports"], summary="Recent report runs (shared by the team).")
    def reports(who: tuple[User, Any] = Depends(signed_in)) -> Response:
        return reply(*who[1].reports(who[0]))

    @api.get("/api/reports/{thread}", tags=["reports"], summary="One run: status, checks, its page.")
    def report(thread: str, who: tuple[User, Any] = Depends(signed_in)) -> Response:
        return reply(*who[1].report(who[0], thread))

    @api.post("/api/reports/{thread}/decision", tags=["reports"],
              summary="Approve or reject at the gate. Approvers only; not the person who started it.")
    def decision(thread: str, req: DecisionRequest,
                 who: tuple[User, Any] = Depends(signed_in)) -> Response:
        return reply(*who[1].decision(who[0], thread, req.model_dump(exclude_none=True)))

    # -- forecast reviews by the demand-planning agent (ADR-0036): HTTP and state store only --

    def person(request: Request) -> Person:
        return Person(*verified(request))

    signed_in_person = Depends(person)

    not_available = {"error": "not_set_up", "message": "Forecast reviews are not available here."}
    refused_words = {"not_a_planner": "Only a demand planner can sign a review.",
                     "four_eyes": "You asked for this review, so another person must sign it."}

    def review_call(fn: Callable[[], tuple[int, dict[str, Any]]]) -> Response:
        """One review action; the package's errors become the service's one error shape."""
        from agentic_reporting import demand_review as dr
        try:
            return reply(*fn())
        except dr.NotAvailable:
            return reply(503, not_available)
        except dr.DailyLimit as e:
            return reply(429, {"error": "limit", "message": f"You have asked for {e.args[0]} "
                               "reviews today, the most allowed. It resets at 00:00 UTC."})
        except (dr.NoSuchReview, dr.AgentNotFound):
            return reply(404, {"error": "not_found", "message": "No such review."})
        except dr.AgentRefused as e:
            if e.status == 403:
                return reply(403, {"error": e.code, "message": refused_words.get(
                    e.code, "The demand-planning agent refused this request.")})
            if e.code == "finished":
                return reply(409, {"error": "finished", "message": "This review is already finished."})
            return reply(502, {"error": "agent_refused",
                               "message": "The demand-planning agent did not accept this request."})
        except dr.AgentUnavailable:
            return reply(502, {"error": "agent_unavailable", "message": "The demand-planning agent "
                               "did not answer. Try again in a minute."})

    def lookup(series_id: str | None, period: str | None, viewer: Viewer) -> tuple[int, dict[str, Any]]:
        if (series_id is None) != (period is None):
            return 400, {"error": "bad_request", "message": "Send both series_id and period, or neither."}
        many = series_id is None
        reviews = get_reviews()
        if reviews is None or not reviews.available():
            return 200, ({"available": False, "reviews": []} if many else
                         {"available": False, "review": None})
        if many:
            return 200, ReviewList(available=True, reviews=reviews.recent(viewer)).model_dump(mode="json")
        view = reviews.find(series_id, period, viewer)
        return 200, ReviewEnvelope(available=True, review=view).model_dump(mode="json")

    def one(review: str, viewer: Viewer) -> tuple[int, dict[str, Any]]:
        from agentic_reporting.demand_review import NoSuchReview
        reviews = get_reviews()
        if reviews is None or not reviews.available():
            return 200, {"available": False, "review": None}
        if not re.fullmatch(REVIEW_ID, review):
            raise NoSuchReview(review)
        return 200, ReviewEnvelope(available=True, review=reviews.one(review, viewer)).model_dump(mode="json")

    def ready() -> Any:
        from agentic_reporting.demand_review import NotAvailable
        reviews = get_reviews()
        if reviews is None:
            raise NotAvailable("off")
        return reviews

    envelope_or_list = {200: {"model": ReviewEnvelope | ReviewList}}
    envelope = {200: {"model": ReviewEnvelope}, 404: {"model": Problem}}

    @api.get("/api/reviews", tags=["reviews"], responses=envelope_or_list,
             summary="Forecast reviews by the demand-planning agent. With series_id and period: "
                     "the newest review of that month, or null. Without: the 10 newest, from our "
                     "own records (no call to the agent).")
    def reviews_public(series_id: str | None = _series_q(),
                       period: str | None = _period_q()) -> Response:
        return review_call(lambda: lookup(series_id, period, Viewer()))

    @api.get("/api/reviews/{review}", tags=["reviews"], responses=envelope,
             summary="One review the sales assistant knows. Finished: from our record, no call.")
    def review_public(review: str) -> Response:
        return review_call(lambda: one(review, Viewer()))

    @api.get("/api/me/reviews", tags=["reviews"], responses=envelope_or_list,
             summary="The same as /api/reviews, with your own flags (asked by you, can you sign).")
    def reviews_me(series_id: str | None = _series_q(),
                   period: str | None = _period_q(), p: Person = signed_in_person) -> Response:
        return review_call(lambda: lookup(series_id, period, p.viewer))

    @api.get("/api/me/reviews/{review}", tags=["reviews"], responses=envelope,
             summary="One review, with your own flags.")
    def review_me(review: str, p: Person = signed_in_person) -> Response:
        return review_call(lambda: one(review, p.viewer))

    @api.post("/api/me/reviews", tags=["reviews"], status_code=202,
              responses={202: {"model": ReviewEnvelope}, 409: {"model": Problem},
                         502: {"model": Problem}},
              summary="Ask the demand-planning agent to review one series and month (A2A). "
                      "At most 10 a day per person through this service.")
    def review_open(req: ReviewOpenRequest, p: Person = signed_in_person) -> Response:
        def go() -> tuple[int, dict[str, Any]]:
            view = ready().open(p.viewer, p.token, req.series_id, req.period, req.investigation_id,
                                again=req.again)
            return 202, ReviewEnvelope(available=True, review=view).model_dump(mode="json")
        try:
            return review_call(go)
        finally:
            _flush_traces()

    @api.post("/api/me/reviews/{review}/decision", tags=["reviews"],
              responses={200: {"model": ReviewEnvelope}, 404: {"model": Problem},
                         409: {"model": Problem}, 502: {"model": Problem}},
              summary="A demand planner approves or declines. The agent checks the planner group "
                      "and that the signer is not the person who asked.")
    def review_decision(review: str, req: ReviewDecisionRequest, p: Person = signed_in_person) -> Response:
        def go() -> tuple[int, dict[str, Any]]:
            from agentic_reporting.demand_review import NoSuchReview
            if not re.fullmatch(REVIEW_ID, review):
                raise NoSuchReview(review)
            view = ready().decide(p.viewer, p.token, review, req.decision, req.comment)
            return 200, ReviewEnvelope(available=True, review=view).model_dump(mode="json")
        try:
            return review_call(go)
        finally:
            _flush_traces()

    return api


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
    """Run the service locally on the fake model (no AWS): ``python -m agentic_reporting.service``."""
    ap = argparse.ArgumentParser(description=main.__doc__)
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--provider", default=os.environ.get("LLM_PROVIDER", "fake"))
    args = ap.parse_args(argv)
    os.environ.setdefault("DEMO_ENABLED", "true")
    os.environ["LLM_PROVIDER"] = args.provider
    os.environ.setdefault("EMBEDDER", "fake" if args.provider == "fake" else "titan")
    import uvicorn
    uvicorn.run("agentic_reporting.service:app", host="127.0.0.1", port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
