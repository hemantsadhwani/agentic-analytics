"""The A2A client: how the sales assistant talks to the demand-planning agent (ADR-0036).

    tokens = ClientCredentials(AppClient(token_url, client_id, secret, resource), http)
    agent = DemandAgent("https://agent.example", tokens, http)
    agent.card()                                   # checked once: skill + interface on our host
    task = agent.send(request, user_token)         # POST <interface>/message:send
    task = agent.get(task_id)                      # GET  <interface>/tasks/{id}
    task = agent.decide(task_id, decision, user_token)

**One address, pinned.** ``DEMAND_AGENT_URL`` names the agent. At first use the client reads
the public card at ``<url>/.well-known/agent-card.json`` and checks two things: the card names
the skill ``review-forecast``, and it offers an HTTP+JSON interface (A2A 1.0) whose address is
on the SAME scheme, host and port as the pinned one. Anything else and the feature reports
"unavailable". The client never follows a redirect and never calls an address it found in a
task: only the pinned origin, only the paths it builds itself.

**Two tokens on a call that acts for a person.** ``Authorization`` carries an OAuth2
client-credentials token: which agent is calling, with ONE scope, the narrowest for the call
(``review.request`` to open, ``review.read`` to read, ``review.sign`` to decide).
``X-User-Authorization`` carries the signed-in person's own access token, exactly as the
service verified it: who the call is for. It is passed through on open and decide only, never
on reads, and this module neither keeps it nor writes it anywhere. The control tower asks with
no person: one token, with the scope ``review.request.tower`` and no other.

**Client tokens are cached in memory** until 60 seconds before they expire: a token request is
billed, so one per scope per hour, not one per call. A 401 from the agent drops that scope's
token, so the next call asks for a fresh one.

**Short timeouts, one careful retry.** Connect 3 s, read 10 s. A read (the card, a task) is
tried once more after a connection error. A send is never retried: the agent might have
received the first one, and a second message would be a second request.

**The transport is injectable.** ``http`` is any ``httpx.Client``: a real one in the service,
one with an ``httpx.MockTransport`` in the tests, or Starlette's ``TestClient`` over the real
agent's ASGI app, in process.

Nothing in this module logs a token, a secret, the agent's note or its status text.
"""

from __future__ import annotations

import base64
import re
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import quote, urlsplit

import httpx

from agentic_reporting.core import tracing
from agentic_reporting.core.demand_review.contract import (
    SCOPE_READ,
    SCOPE_REQUEST,
    SCOPE_SIGN,
    SCOPE_TOWER,
    SKILL_ID,
    USER_TOKEN_HEADER,
    PlannerDecision,
    ReviewRequest,
    to_wire,
)
from agentic_reporting.core.demand_review.errors import AgentNotFound, AgentRefused, AgentUnavailable

A2A_VERSION = "1.0"
AGENT_NAME = "demand-planner"      # the agent we call, as our trace names it
TRACE_HEADER = "traceparent"       # W3C trace context (A2A recommends it; ADR-0037)
BINDING = "HTTP+JSON"
CARD_PATH = "/.well-known/agent-card.json"
TIMEOUT = httpx.Timeout(10.0, connect=3.0)
EARLY_S = 60                      # a cached token is dropped this long before it expires
MAX_BYTES = 1_000_000             # a bigger reply is not read
CARD_RETRY_S = 60.0               # after a failed card check, try again at most this often
TASK_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")   # a task id we put in a path
RETRY_ON = (httpx.ConnectError, httpx.ConnectTimeout)


class TokenSource(Protocol):
    def token(self, scope: str) -> str: ...

    def drop(self, scope: str) -> None: ...


def new_id() -> str:
    return str(uuid.uuid4())


def origin(url: str) -> tuple[str, str]:
    """(scheme, host[:port]) of a URL, lower-cased: what "the same host" compares."""
    p = urlsplit(url)
    return p.scheme.lower(), p.netloc.lower()


@dataclass(frozen=True)
class AppClient:
    """The sales assistant's Cognito app client: where to ask for tokens, its id and secret,
    and the resource server whose scopes it asks for. The secret never shows in a repr."""
    token_url: str
    client_id: str
    secret: str = field(repr=False)
    resource: str


class ClientCredentials:
    """OAuth2 client credentials from Cognito, one token per scope, cached in memory.

    ``POST token_url`` with HTTP Basic ``client_id:secret`` and the form
    ``grant_type=client_credentials&scope=<resource>/<scope>``. The reply's ``access_token``
    is kept until ``EARLY_S`` before ``expires_in`` runs out. One lock: two threads that miss
    the cache at once make one request, not two."""

    def __init__(self, app: AppClient, http: httpx.Client,
                 clock: Callable[[], float] = time.time) -> None:
        if not (app.token_url and app.client_id and app.secret and app.resource):
            raise ValueError("token_url, client_id, secret and resource are all required")
        self.token_url, self.resource = app.token_url, app.resource.rstrip("/")
        self.http, self.clock = http, clock
        raw = f"{app.client_id}:{app.secret}".encode()
        self._basic = "Basic " + base64.b64encode(raw).decode("ascii")
        self._cache: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()
        self.requests = 0                       # token requests made (each one is billed)

    def token(self, scope: str) -> str:
        with self._lock:
            hit = self._cache.get(scope)
            if hit is not None and self.clock() < hit[1]:
                return hit[0]
            try:
                r = self.http.post(self.token_url, headers={"Authorization": self._basic},
                                   data={"grant_type": "client_credentials",
                                         "scope": f"{self.resource}/{scope}"},
                                   timeout=TIMEOUT)
            except httpx.HTTPError as e:
                raise AgentUnavailable(f"token request failed: {type(e).__name__}") from None
            self.requests += 1
            if r.status_code != 200:
                raise AgentUnavailable(f"token request answered HTTP {r.status_code}")
            try:
                body = r.json()
                access, expires = body["access_token"], float(body["expires_in"])
                kind = str(body.get("token_type", "Bearer"))
            except (ValueError, KeyError, TypeError):
                raise AgentUnavailable("token reply not understood") from None
            if not isinstance(access, str) or not access or kind.lower() != "bearer":
                raise AgentUnavailable("token reply not understood")
            until = self.clock() + expires - EARLY_S
            if until > self.clock():
                self._cache[scope] = (access, until)
            return access

    def drop(self, scope: str) -> None:
        with self._lock:
            self._cache.pop(scope, None)


class DemandAgent:
    """The demand-planning agent at one pinned address, over A2A 1.0 HTTP+JSON."""

    def __init__(self, url: str, tokens: TokenSource, http: httpx.Client | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        scheme, host = origin(url)
        if scheme not in ("https", "http") or not host:
            raise ValueError("DEMAND_AGENT_URL must be an http(s) address")
        self.url = url.rstrip("/")
        self.tokens = tokens
        self.http = http or httpx.Client(timeout=TIMEOUT, follow_redirects=False)
        self.clock = clock
        self.name = ""
        self.interface: str | None = None      # the checked HTTP+JSON address, once known
        self.card_ok: bool | None = None       # None: not checked yet (health reads this)
        self._card_at = 0.0
        self._lock = threading.Lock()

    @property
    def card_url(self) -> str:
        return self.url + CARD_PATH

    @property
    def host(self) -> str:
        return origin(self.url)[1]

    # --- the card ---------------------------------------------------------------------------

    def card(self) -> str:
        """The checked HTTP+JSON interface address. Raises ``AgentUnavailable`` when the card
        cannot be read or fails the pin. A success is kept for the process; a failure is
        re-checked at most once a minute."""
        with self._lock:
            if self.card_ok and self.interface:
                return self.interface
            if self.card_ok is False and self.clock() - self._card_at < CARD_RETRY_S:
                raise AgentUnavailable("the agent card failed its check")
            self._card_at = self.clock()
            try:
                card = self._json(self._call("GET", self.card_url))
                self.interface, self.name = self._check(card)
            except AgentUnavailable:
                self.card_ok = False
                raise
            except (AgentRefused, AgentNotFound) as e:
                self.card_ok = False
                raise AgentUnavailable("the agent card could not be read") from e
            self.card_ok = True
            return self.interface

    def _check(self, card: Any) -> tuple[str, str]:
        """The pin: our skill, and an HTTP+JSON 1.0 interface on the pinned origin."""
        if not isinstance(card, dict):
            raise AgentUnavailable("the agent card is not an object")
        skills = card.get("skills") if isinstance(card.get("skills"), list) else []
        if not any(isinstance(s, dict) and s.get("id") == SKILL_ID for s in skills):
            raise AgentUnavailable(f"the agent card does not name the skill {SKILL_ID}")
        pinned = origin(self.url)
        faces = card.get("supportedInterfaces") if isinstance(card.get("supportedInterfaces"), list) else []
        for f in faces:
            if not isinstance(f, dict) or f.get("protocolBinding") != BINDING:
                continue
            if str(f.get("protocolVersion", "")) != A2A_VERSION or not isinstance(f.get("url"), str):
                continue
            if origin(f["url"]) == pinned:
                name = card.get("name") if isinstance(card.get("name"), str) else ""
                return f["url"].rstrip("/"), name[:80]
        raise AgentUnavailable("the agent card has no HTTP+JSON 1.0 interface on the pinned host")

    # --- the three calls ----------------------------------------------------------------------

    def send(self, request: ReviewRequest, user_token: str | None) -> dict[str, Any]:
        """Open a review for a person; ``user_token`` None: for the control tower. Returns the task.
        Never retried."""
        body = {"message": message(to_wire(request.model_dump(mode="json"))),
                "configuration": {"returnImmediately": True}}
        url = self.card() + "/message:send"
        with tracing.observation(AGENT_NAME, as_type="agent", kind="client",
                                 metadata={"operation": "open"}):
            out = self._json(self._call("POST", url, scope=SCOPE_REQUEST if user_token else SCOPE_TOWER,
                                        user_token=user_token, body=body))
            task = _task_of(out)
            tracing.annotate(task=task.get("id"))
        return task

    def get(self, task_id: str) -> dict[str, Any]:
        """Read one task. Retried once after a connection error. No user token."""
        if not TASK_ID.fullmatch(task_id or ""):
            raise AgentNotFound("not a task id")
        out = self._json(self._call("GET", f"{self.card()}/tasks/{quote(task_id, safe='')}",
                                    scope=SCOPE_READ))
        task = out.get("task", out) if isinstance(out, dict) else out
        return _checked_task(task)

    def decide(self, task_id: str, decision: PlannerDecision, user_token: str) -> dict[str, Any]:
        """Deliver a planner's decision to a task that waits for one. Never retried."""
        if not TASK_ID.fullmatch(task_id or ""):
            raise AgentNotFound("not a task id")
        body = {"message": message(to_wire(decision.model_dump(mode="json")), task_id=task_id)}
        url = self.card() + "/message:send"
        with tracing.observation(AGENT_NAME, as_type="agent", kind="client",
                                 metadata={"operation": "sign", "task": task_id}):
            out = self._json(self._call("POST", url, scope=SCOPE_SIGN,
                                        user_token=user_token, body=body))
        return _task_of(out)

    # --- HTTP -----------------------------------------------------------------------------

    def _call(self, method: str, url: str, *, scope: str | None = None,
              user_token: str | None = None, body: dict[str, Any] | None = None) -> httpx.Response:
        """One call to the pinned origin; the agent's refusals become our errors. A read (GET:
        the card, a task) is tried once more after a connection error; a send never is."""
        if origin(url) != origin(self.url):          # belt and braces: only the pinned origin
            raise AgentUnavailable("refused to call an address off the pinned host")
        headers = self._headers(scope, user_token)
        tries = 2 if method == "GET" else 1
        r = self._request(method, url, headers, body, tries)
        return self._accepted(r, scope)

    def _headers(self, scope: str | None, user_token: str | None) -> dict[str, str]:
        """The A2A version, JSON, the agent's token for ``scope``, the person's token, and the
        trace context: each only when there is one."""
        headers = {"A2A-Version": A2A_VERSION, "Accept": "application/json"}
        if scope is not None:
            headers["Authorization"] = f"Bearer {self.tokens.token(scope)}"
        if user_token is not None:
            headers[USER_TOKEN_HEADER] = f"Bearer {user_token}"
        if (parent := tracing.traceparent()) is not None:
            headers[TRACE_HEADER] = parent     # W3C trace context: the agent's spans join ours
        return headers

    def _request(self, method: str, url: str, headers: dict[str, str], body: dict[str, Any] | None,
                 tries: int) -> httpx.Response:
        """The HTTP request, made up to ``tries`` times while the connection fails; any other
        transport error ends it at once. Never follows a redirect."""
        for attempt in range(1, tries + 1):
            try:
                return self.http.request(method, url, headers=headers, json=body, timeout=TIMEOUT,
                                         follow_redirects=False)
            except RETRY_ON as e:
                if attempt == tries:
                    raise AgentUnavailable(f"could not reach the agent: {type(e).__name__}") from None
            except httpx.HTTPError as e:
                raise AgentUnavailable(f"the call failed: {type(e).__name__}") from None
        raise AgentUnavailable("no attempt was made")

    def _accepted(self, r: httpx.Response, scope: str | None) -> httpx.Response:
        """The response when the agent answered 200; else its answer as our error."""
        if r.status_code == 401:
            if scope is not None:
                self.tokens.drop(scope)                # maybe revoked: ask for a fresh one next time
            raise AgentRefused(401, "not_signed_in")
        if r.status_code == 403:
            raise AgentRefused(403, _error_code(r))
        if r.status_code == 404:
            raise AgentNotFound("no such task")
        if r.status_code == 400:
            raise AgentRefused(400, "finished" if _finished(r) else "bad_request")
        if r.status_code != 200:
            raise AgentUnavailable(f"the agent answered HTTP {r.status_code}")
        return r

    @staticmethod
    def _json(r: httpx.Response) -> Any:
        if len(r.content) > MAX_BYTES:
            raise AgentUnavailable("the agent's reply is too large")
        try:
            return r.json()
        except ValueError:
            raise AgentUnavailable("the agent's reply is not JSON") from None


def message(data: dict[str, Any], task_id: str | None = None) -> dict[str, Any]:
    """One A2A user message with one typed data part, a fresh message id."""
    m: dict[str, Any] = {"messageId": new_id(), "role": "ROLE_USER",
                         "parts": [{"data": data, "mediaType": "application/json"}]}
    if task_id is not None:
        m["taskId"] = task_id
    return m


_CODE = re.compile(r"^[a-z_]{1,40}$")


def _error_code(r: httpx.Response) -> str:
    """The ``error`` of a 403 body, if it is a plain code; else ``forbidden``."""
    try:
        code = r.json().get("error")
    except (ValueError, AttributeError):
        return "forbidden"
    return code if isinstance(code, str) and _CODE.fullmatch(code) else "forbidden"


def _finished(r: httpx.Response) -> bool:
    """A 400 for a message to a task that has already ended (the SDK's FAILED_PRECONDITION)."""
    try:
        err = r.json().get("error") or {}
    except (ValueError, AttributeError):
        return False
    return isinstance(err, dict) and err.get("status") == "FAILED_PRECONDITION"


def _task_of(out: Any) -> dict[str, Any]:
    if not isinstance(out, dict) or not isinstance(out.get("task"), dict):
        raise AgentUnavailable("the agent answered without a task")
    return _checked_task(out["task"])


def _checked_task(task: Any) -> dict[str, Any]:
    """A task as far as we use it: an id we can put in a path and a status with a state."""
    if (not isinstance(task, dict) or not isinstance(task.get("id"), str)
            or not TASK_ID.fullmatch(task["id"]) or not isinstance(task.get("status"), dict)
            or not isinstance(task["status"].get("state"), str)):
        raise AgentUnavailable("the agent's task is not understood")
    return task
