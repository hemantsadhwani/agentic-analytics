"""The agent service: one FastAPI app, one Docker image, two runtimes (ADR-0029).

    uvicorn agentic_reporting.service:app --port 8080        # what the image runs
    python -m agentic_reporting.service --port 8080          # the same, fake model, offline

    GET  /healthz                         liveness: the process is up (builds nothing)
    GET  /api/health                      the chat core's health: model, today's budget
    POST /api/ask                         {"question", "metric"?}  -> the checked answer
    POST /api/ask/stream                  the same, as Server-Sent Events (progress, then answer)
    POST /api/me/ask                      {"message", "thread"?}   -> your turn (signed in)
    GET  /api/me/threads | /api/me/threads/{id} | /api/me/memory
    POST /api/reports/run                 {"skill"}  -> 202, a run is queued
    GET  /api/reports | /api/reports/{thread}
    POST /api/reports/{thread}/decision   {"decision", "note"?, "edits"?}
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
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Receive, Scope, Send

from agentic_reporting.demo_api import MAX_QUESTION, log
from agentic_reporting.identity import NotSignedIn, User, is_google, user_from_claims
from agentic_reporting.tokens import TokenVerifier, bearer, verifier_from_env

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


# --- the app -----------------------------------------------------------------------------------

def create_app(get_app: Callable[[], Any] | None = None, get_web: Callable[[], Any] | None = None,
               verifier: TokenVerifier | None | str = "env") -> FastAPI:
    """Build the service. The three arguments exist for tests; in a deployment they default
    to the cloud chat app (``cloud_api``), the web gate (``web_api``) and the env verifier."""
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

    def signed_in(request: Request) -> tuple[User, Any]:
        token = bearer(request.headers.get("authorization"))
        try:
            if verifier is None:
                raise NotSignedIn("sign-in is not set up here")
            claims = verifier.verify(token)
            user = user_from_claims(claims)
        except NotSignedIn as e:
            raise StarletteHTTPException(401, f"Please sign in ({e}).") from e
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

    # -- the signed-in web gate (ADR-0025): same routes, same rules, token checked here --

    @api.post("/api/me/ask", tags=["me"], summary="A turn in your own chat, with follow-ups.")
    async def me_ask(req: TurnRequest, who: tuple[User, Any] = Depends(signed_in)) -> Response:
        user, web = who
        code, body = await on_core(lambda: web.ask(user, req.model_dump(exclude_none=True), get_app()))
        _flush_traces()
        return reply(code, body)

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
