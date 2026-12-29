"""The front door: every sign-in rule, enforced by our code before the A2A SDK sees a request.

The SDK enforces nothing: it reads the card's security section but never checks a token. And
an error raised inside its context builder comes back as HTTP 200 with JSON-RPC -32603 and the
exception's text. So the rules live here, in an ASGI middleware in front of the whole app,
and a refusal is real HTTP:

* ``401`` (with ``WWW-Authenticate: Bearer``): no agent token, or one that is not valid
  (signature, issuer, expiry, ``token_use``, ``client_id``: ``agentic_reporting.core.tokens``);
* ``403 {"error": ..., "message": ...}``: ``missing_scope``, ``no_user`` (the person's token is
  missing or not valid), ``not_a_planner``, ``four_eyes`` (the signer asked for the review);
* ``404``: a path this agent does not serve; ``400``: a body it cannot read or an operation it
  does not offer (streaming, push notifications, the extended card); ``413``: too large.

Operation and requirement (both bindings: JSON-RPC's ``method``, HTTP+JSON's path):

====================================  ================  ==============================
operation                             agent scope       person's token
====================================  ================  ==============================
SendMessage, no task id (open)        review.request    any signed-in person
SendMessage, no task id (tower)       review.request.   must be absent
                                      tower
SendMessage on a task (sign)          review.sign       a demand planner, not the requester
GetTask, ListTasks (read)             review.read       not needed
CancelTask (cancel)                   review.request    not needed
====================================  ================  ==============================

**The tower's own way in** (ADR-0036, amended 29 Dec 2026). The control tower asks for a review when no
person is signed in. It sends a token with ``review.request.tower`` and no person's token; the asker is
then ``system:tower``. That scope opens a review and does nothing else.

The four-eyes check needs the task: the door reads it once (one consistent read) before the
SDK runs. A refused call never reaches the SDK, so it changes nothing in the store.

The door passes who called (``Caller``, from the verified claims only) to the app in the ASGI
scope; ``app.ReviewContextBuilder`` puts it on the SDK's call context. Tokens go no further:
never stored, never logged, never in a task.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import agentic_reporting.core.tracing as tracing
from agentic_reporting.core.identity import NotSignedIn, groups_from_claim
from agentic_reporting.core.tokens import TokenVerifier, bearer
from demand_agent.card import BASE_URL
from demand_agent.contracts import (
    PLANNER_GROUP,
    SCOPE_READ,
    SCOPE_REQUEST,
    SCOPE_SIGN,
    SCOPE_TOWER,
    TOWER,
    USER_TOKEN_HEADER,
)
from demand_agent.events import log

CARD_PATH = "/.well-known/agent-card.json"
RPC_PATH = "/"
MAX_BODY = 64 * 1024              # a request is one small JSON part; anything larger is refused
SCOPE_KEY = "demand_caller"       # where the door leaves the Caller in the ASGI scope
REALM = 'Bearer realm="demand-agent"'

# operation -> (agent scope, needs the person's token)
NEEDS: dict[str, tuple[str, bool]] = {"open": (SCOPE_REQUEST, True), "sign": (SCOPE_SIGN, True),
                                      "open_as_tower": (SCOPE_TOWER, False),
                                      "read": (SCOPE_READ, False), "cancel": (SCOPE_REQUEST, False)}
RPC_METHODS = {"GetTask": "read", "ListTasks": "read", "CancelTask": "cancel"}
_TASK = re.compile(r"^/tasks/([^/:]+)$")
_CANCEL = re.compile(r"^/tasks/([^/:]+):cancel$")

Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


@dataclass(frozen=True)
class Caller:
    """Who is calling, from verified tokens only."""
    agent: str                          # the agent token's client id
    scopes: frozenset[str]              # short names held: review.request, review.read, ...
    user: str | None = None             # who asks: the person's ``sub``, or TOWER; None for a read
    groups: frozenset[str] = frozenset()

    @property
    def planner(self) -> bool:
        return PLANNER_GROUP in self.groups


class Signin:
    """The two token checks: the calling agent's (client credentials) and the person's."""

    def __init__(self, agent: TokenVerifier, user: TokenVerifier, resource: str) -> None:
        self.agent, self.user, self.resource = agent, user, resource

    def agent_scopes(self, token: str | None) -> tuple[str, frozenset[str]]:
        claims = self.agent.verify(token)
        prefix = f"{self.resource}/"
        held = str(claims.get("scope") or "").split()
        return str(claims["client_id"]), frozenset(s[len(prefix):] for s in held
                                                   if s.startswith(prefix))

    def person(self, token: str | None) -> tuple[str, frozenset[str]]:
        claims = self.user.verify(token)
        return str(claims["sub"]), frozenset(groups_from_claim(claims.get("cognito:groups")))


class Refused(Exception):
    def __init__(self, status: int, code: str, message: str, challenge: str | None = None) -> None:
        super().__init__(code)
        self.status, self.code, self.message, self.challenge = status, code, message, challenge


def base_url(scope: Scope) -> str:
    host = dict(scope.get("headers") or []).get(b"host", b"").decode("latin-1")
    if not host and scope.get("server"):
        name, port = scope["server"]
        host = f"{name}:{port}" if port else str(name)
    return f"{scope.get('scheme', 'https')}://{host or 'localhost'}"


def route_of(method: str, path: str) -> tuple[str, str | None] | None:
    """(binding or operation, task id) for a path this agent serves; None for any other."""
    if path == RPC_PATH and method == "POST":
        return "rpc", None
    if path == "/message:send" and method == "POST":
        return "send", None
    if path == "/tasks" and method == "GET":
        return "read", None
    if (m := _TASK.match(path)) and method == "GET":
        return "read", m.group(1)
    if (m := _CANCEL.match(path)) and method == "POST":
        return "cancel", m.group(1)
    return None


def _json(body: bytes) -> dict[str, Any]:
    try:
        value = json.loads(body or b"null")
    except ValueError:
        value = None
    if not isinstance(value, dict):
        raise Refused(400, "bad_request", "The body must be one JSON object.")
    return value


def _send_kind(message: Any) -> tuple[str, str | None]:
    """open or sign, from the message's task id. Both spellings count: the protobuf JSON
    parser behind the SDK accepts ``task_id`` as well as ``taskId``, so the door must too."""
    if not isinstance(message, dict):
        raise Refused(400, "bad_request", "A send needs a message object.")
    given = [message[k] for k in ("taskId", "task_id") if message.get(k) not in (None, "")]
    if not given:
        return "open", None
    # Type first: a list or an object is not hashable, and must be a 400, not a crash.
    if not all(isinstance(t, str) for t in given) or len(set(given)) != 1:
        raise Refused(400, "bad_request", "The message names its task more than once, or not as text.")
    return "sign", given[0]


def operation(kind: str, task_id: str | None, body: bytes) -> tuple[str, str | None]:
    if kind == "rpc":
        req = _json(body)
        method = req.get("method")
        if method == "SendMessage":
            params = req.get("params")
            return _send_kind(params.get("message") if isinstance(params, dict) else None)
        if isinstance(method, str) and method in RPC_METHODS:    # a list or object: not offered
            return RPC_METHODS[method], None
        raise Refused(400, "not_supported", "This agent does not offer that method. Its card "
                                            "lists what it offers.")
    if kind == "send":
        return _send_kind(_json(body).get("message"))
    return kind, task_id


async def answer(send: Send, status: int, payload: dict[str, Any],
                 extra: list[tuple[bytes, bytes]] | None = None) -> None:
    data = json.dumps(payload).encode("utf-8")
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(data)).encode()), *(extra or [])]})
    await send({"type": "http.response.body", "body": data})


async def read_body(receive: Receive, limit: int) -> bytes:
    chunks, size = [], 0
    while True:
        msg = await receive()
        if msg["type"] == "http.disconnect":
            break
        chunk = msg.get("body", b"")
        size += len(chunk)
        if size > limit:
            raise Refused(413, "too_large", f"The body is over {limit} bytes.")
        chunks.append(chunk)
        if not msg.get("more_body"):
            break
    return b"".join(chunks)


def replay(body: bytes) -> Receive:
    sent = False

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}
    return receive


AGENT_NAME = "demand-planner"          # this agent, as the trace names it
TRACE_HEADER = "traceparent"           # W3C trace context


def header_of(scope: Scope, name: str) -> str | None:
    wanted = name.lower().encode("latin-1")
    for k, v in scope.get("headers") or []:
        if k.lower() == wanted:
            return v.decode("latin-1")
    return None


class Door:
    """ASGI middleware: the card is public; every other call proves who it is first."""

    def __init__(self, app: ASGIApp, signin: Signin,
                 requested_by: Callable[[str], str | None], max_body: int = MAX_BODY) -> None:
        self.app, self.signin, self.requested_by, self.max_body = app, signin, requested_by, max_body

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        BASE_URL.set(base_url(scope))
        method, path = scope["method"], scope["path"]
        if path == CARD_PATH and method in ("GET", "HEAD"):
            await self.app(scope, receive, send)
            return
        try:
            caller, body = await self.check(scope, receive, method, path)
        except Refused as r:
            extra = [(b"www-authenticate", r.challenge.encode())] if r.challenge else None
            log("refused", None, None, status=r.status, code=r.code, method=method, path=path)
            await answer(send, r.status, {"error": r.code, "message": r.message}, extra)
            return
        scope[SCOPE_KEY] = caller
        if method != "POST":                         # a read: no span, no trace taken over
            await self.app(scope, replay(body), send)
            return
        # The caller proved who it is, so its trace context is taken: this agent's spans join
        # the caller's trace. An unsigned call never reaches this line.
        with tracing.remote(header_of(scope, TRACE_HEADER)), tracing.observation(
                AGENT_NAME, as_type="agent", kind="server",
                metadata={"path": path, "caller": caller.agent}):
            await self.app(scope, replay(body), send)

    async def check(self, scope: Scope, receive: Receive, method: str,
                    path: str) -> tuple[Caller, bytes]:
        found = route_of(method, path)
        if found is None:
            raise Refused(404, "not_found", "No such endpoint. The agent card lists what this "
                                            "agent offers.")
        headers = {k.decode("latin-1").lower(): v.decode("latin-1")
                   for k, v in scope.get("headers") or []}
        try:
            agent, scopes = self.signin.agent_scopes(bearer(headers.get("authorization")))
        except NotSignedIn as e:
            # RFC 6750: no token gets a bare challenge; a bad one says invalid_token. The body
            # never says which check failed, so it teaches a forger nothing.
            challenge = REALM if str(e) == "no token" else f'{REALM}, error="invalid_token"'
            raise Refused(401, "unauthorized", "Send a valid agent access token: Authorization: "
                                               "Bearer <token>.", challenge) from None
        body = await read_body(receive, self.max_body)
        op, task_id = operation(found[0], found[1], body)
        user_token = headers.get(USER_TOKEN_HEADER.lower())
        if op == "open" and user_token is None and SCOPE_TOWER in scopes:
            op = "open_as_tower"
        need, person = NEEDS[op]
        if need not in scopes:
            raise Refused(403, "missing_scope", f"The agent token lacks the scope "
                                                f"{self.signin.resource}/{need}.")
        if not person:
            asker = TOWER if op == "open_as_tower" else None
            return Caller(agent=agent, scopes=scopes, user=asker), body
        try:
            sub, groups = self.signin.person(bearer(user_token))
        except NotSignedIn:
            raise Refused(403, "no_user", f"This call acts for a person: send their access "
                                          f"token in {USER_TOKEN_HEADER}.") from None
        caller = Caller(agent=agent, scopes=scopes, user=sub, groups=groups)
        if op == "sign":
            self._may_sign(caller, task_id)
        return caller, body

    def _may_sign(self, caller: Caller, task_id: str | None) -> None:
        """Refuse a signer who is no demand planner, or who asked for the review."""
        if not caller.planner:
            raise Refused(403, "not_a_planner", "Only a demand planner may sign a review.")
        if task_id is not None and self.requested_by(task_id) == caller.user:
            raise Refused(403, "four_eyes", "The person who asked for a review may not sign it.")
