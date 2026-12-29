"""A fake demand-planning agent that speaks A2A 1.0 HTTP+JSON as the official SDK does, offline.

The wire shapes are copied from a spike of the official SDK server (a2a-sdk 1.4.1, 16 Dec
2026): the public card, ``POST <interface>/message:send`` answering ``{"task": {...}}``,
``GET <interface>/tasks/{id}`` answering the task itself, ``status.message`` with ``text`` or
``data`` parts, ``artifacts`` with ``parts``, camelCase ``metadata``, numbers inside data parts
as floats (protobuf ``Struct``), a message to a finished task answered 400
``FAILED_PRECONDITION``. The door rules are the agent's (ADR-0036): 401 without a client token,
403 ``{"error": "missing_scope" | "no_user" | "not_a_planner" | "four_eyes"}``. A new request for
a series and month follows the agent's rules since 17 Dec 2026: refused as ``duplicate`` while a
review of it runs, a review that waits for a planner is replaced (CANCELED), a finished one
stands aside.

Plug it into the client as an ``httpx.MockTransport``. It also plays Cognito's token endpoint.
Other test modules import ``FakeAgent``, ``agent_for``, ``user_token`` and ``VERDICT`` from here;
the tests at the bottom prove the fake itself speaks the saved format.
"""

from __future__ import annotations

import base64
import json
import time
import uuid
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

jwt = pytest.importorskip("jwt")

from agentic_reporting.core.demand_review.contract import from_wire, to_wire  # noqa: E402

AGENT = "https://agent.example"
REST = f"{AGENT}/a2a/rest"
TOKEN_URL = "https://auth.example/oauth2/token"
CLIENT_ID, SECRET, RESOURCE = "caller-app", "s3cr3t-value", "aref-dev-demand"
PLANNER = "demand-planner"
DONE = "The review is complete. It asks for no model review, so no sign-off is needed."
REPLACED = "Replaced by a newer review of the same series and month."
STATE = {"submitted": "TASK_STATE_SUBMITTED", "working": "TASK_STATE_WORKING",
         "input_required": "TASK_STATE_INPUT_REQUIRED", "completed": "TASK_STATE_COMPLETED",
         "rejected": "TASK_STATE_REJECTED", "failed": "TASK_STATE_FAILED",
         "canceled": "TASK_STATE_CANCELED"}


def user_token(sub: str, groups: list[str] | None = None) -> str:
    """A Cognito-shaped access token (HS256 here: the fake reads it unverified, as a stand-in
    for the agent's own verification)."""
    now = int(time.time())
    return jwt.encode({"sub": sub, "token_use": "access", "cognito:groups": groups or [],
                       "iat": now, "exp": now + 3600}, "k" * 32, algorithm="HS256")


def floats(v: Any) -> Any:
    """Numbers as protobuf Struct sends them: every number a float."""
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return v
    if isinstance(v, int | float):
        return float(v)
    if isinstance(v, list):
        return [floats(x) for x in v]
    return {k: floats(x) for k, x in v.items()}


MODELS = [  # name, champion, baseline, wape, bias, forecast, error  (fixture numbers)
    ("auto_arima", True, False, 9.8, 1.2, 11505, 19.1),
    ("auto_ets", False, False, 10.4, -0.6, 10444, 8.1),
    ("theta", False, False, 10.9, 2.3, 11720, 21.3),
    ("mstl", False, False, 11.6, 0.4, 11880, 23.0),
    ("lightgbm", False, False, 12.2, -1.9, 10610, 9.8),
    ("croston", False, False, 14.8, 3.1, 12010, 24.3),
    ("seasonal_naive", False, True, 16.5, -2.4, 13230, 36.9),
    ("naive", False, True, 18.9, 0.7, 14973, 55.0),
]


def VERDICT(review_id: str, requested_by: str, sign_off: dict[str, Any] | None = None,  # noqa: N802
            series_id: str = "total", period: str = "2013-06") -> dict[str, Any]:
    """A realistic ReviewVerdict: total units, June 2013, forecast 11,505 against 9,662."""
    return {
        "kind": "forecast_review", "version": 1, "review_id": review_id, "series_id": series_id,
        "period": period,
        "record": {"forecast_p50": 11505, "p10": 10784, "p90": 20197, "actual": 9662,
                   "band_level": 80, "inside_band": False, "error_pct": 19.07},
        "champion": "auto_arima", "best_other": "auto_ets", "gain_pct": -6.1,
        "models": [{"model_name": n, "is_champion": c, "is_baseline": b, "wape_pct": w, "bias_pct": bi,
                    "forecast": f, "error_pct": e} for n, c, b, w, bi, f, e in MODELS],
        "miss": {"abs_error_pct": 19.07, "typical_abs_error_pct": 7.4, "times_typical": 2.58,
                 "closer_models": ["auto_ets"]},
        "verdict": "watch",
        "reasons": ["The champion auto_arima missed 2013-06 by 19.1%, 2.6 times its typical miss of 7.4%.",
                    "auto_ets missed by 8.1%, under half the champion's miss.",
                    "auto_arima keeps the lowest WAPE over every origin: 9.8% against 10.4%."],
        "note": "June fell below every model's band. The champion still leads over the backtest; "
                "watch July before changing it.",
        "note_source": "model",
        "basis": {"store_run_id": "run-20261215-0412", "trained_through": "2014-01",
                  "data_hash": "sha256:9f2c41d0", "git_commit": "941b1d0",
                  "origins": ["2013-01", "2013-02", "2013-03", "2013-04", "2013-05", "2013-06"],
                  "models": [m[0] for m in MODELS]},
        "model_calls": 1, "cost_usd": 0.0004, "seconds": 6.2, "requested_by": requested_by,
        "sign_off": sign_off,
    }


def card(url: str = REST, skill: str = "review-forecast", binding: str = "HTTP+JSON",
         version: str = "1.0") -> dict[str, Any]:
    """The card as the SDK serves it (shape of the spike's wire_agent_card.json)."""
    return {"name": "demand-planning-agent", "description": "Reviews a demand forecast.",
            "supportedInterfaces": [
                {"url": f"{AGENT}/a2a/jsonrpc", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"},
                {"url": url, "protocolBinding": binding, "protocolVersion": version}],
            "version": "1.0.0",
            "capabilities": {"streaming": False, "pushNotifications": False, "extendedAgentCard": False},
            "securitySchemes": {"oauth": {"oauth2SecurityScheme": {"flows": {"clientCredentials": {
                "tokenUrl": TOKEN_URL, "scopes": {f"{RESOURCE}/review.read": "read"}}}}}},
            "defaultInputModes": ["application/json"], "defaultOutputModes": ["application/json"],
            "skills": [{"id": skill, "name": "Review forecast", "description": "Re-tests the models.",
                        "tags": ["forecast"], "inputModes": ["application/json"],
                        "outputModes": ["application/json"]}]}


class FakeAgent:
    """The agent and the token endpoint, as one ``httpx.MockTransport`` handler.

    ``calls``: every request seen (method, url, headers, json body). ``tokens_issued``: per
    scope. ``refuse_now`` / ``refuse_late``: {series_id: refusal code}. ``advance(id, state)``
    moves a task; ``auto`` (default True) moves an open task one step per read:
    submitted → working → input_required (with the verdict)."""

    def __init__(self, *, card_body: dict[str, Any] | None = None, card_status: int = 200,
                 auto: bool = True) -> None:
        self.card_body = card_body if card_body is not None else card()
        self.card_status = card_status
        self.auto = auto
        self.calls: list[dict[str, Any]] = []
        self.tasks: dict[str, dict[str, Any]] = {}
        self.issued: dict[str, str] = {}            # token -> scope
        self.tokens_issued: dict[str, int] = {}
        self.refuse_now: dict[str, str] = {}
        self.refuse_late: dict[str, str] = {}
        self.connect_failures = 0                    # the next N requests fail to connect
        self.expires_in = 3600
        self.revoked: set[str] = set()

    # --- helpers ---------------------------------------------------------------------------

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def agent_calls(self) -> list[dict[str, Any]]:
        return [c for c in self.calls if c["url"].startswith(AGENT)]

    def _task(self, tid: str, state: str, *, text: str | None = None, data: dict[str, Any] | None = None,
              meta: dict[str, Any] | None = None, artifact: dict[str, Any] | None = None) -> dict[str, Any]:
        t = self.tasks.get(tid) or {"id": tid, "contextId": str(uuid.uuid4()), "history": [],
                                     "metadata": meta or {}}
        status: dict[str, Any] = {"state": STATE[state], "timestamp": "2026-12-17T09:30:00.000000Z"}
        parts = ([{"text": text}] if text else []) + ([{"data": floats(to_wire(data))}] if data else [])
        if parts:
            status["message"] = {"messageId": str(uuid.uuid4()), "contextId": t["contextId"],
                                 "taskId": tid, "role": "ROLE_AGENT", "parts": parts}
        t["status"] = status
        if artifact is not None:
            t["artifacts"] = [{"artifactId": "forecast-review", "name": "forecast-review",
                               "parts": [{"data": floats(to_wire(artifact))}]}]
        self.tasks[tid] = t
        return t

    def advance(self, tid: str, state: str, **kw: Any) -> dict[str, Any]:
        t = self.tasks[tid]
        meta = t["metadata"]
        if state == "working":
            return self._task(tid, "working", text=kw.get("text", "Re-testing model 3 of 8: auto_ets"))
        if state == "input_required":
            return self._task(tid, "input_required", text="Waiting for a demand planner.",
                              artifact=kw.get("verdict") or VERDICT(tid, meta["requestedBy"],
                                                                     series_id=meta["seriesId"],
                                                                     period=meta["period"]))
        if state in ("rejected", "failed"):
            return self._task(tid, state, text=kw.get("text", "Refused."), data=kw.get("data"))
        if state == "completed" and not kw:
            return self._task(tid, "completed", text=DONE,
                              artifact=VERDICT(tid, meta["requestedBy"], series_id=meta["seriesId"],
                                               period=meta["period"]))
        return self._task(tid, state, **kw)

    def refusal(self, code: str, review_id: str | None = None) -> dict[str, Any]:
        return {"kind": "forecast_review_refusal", "version": 1, "code": code,
                "message": f"Refused by code: {code}.", "review_id": review_id}

    # --- the handler ---------------------------------------------------------------------

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = None
        if request.content:
            try:
                body = json.loads(request.content)
            except ValueError:
                body = parse_qs(request.content.decode())
        self.calls.append({"method": request.method, "url": str(request.url),
                           "headers": dict(request.headers), "body": body})
        if self.connect_failures:
            self.connect_failures -= 1
            raise httpx.ConnectError("connection refused", request=request)
        url = str(request.url)
        if url == TOKEN_URL:
            return self._token(request)
        if not url.startswith(AGENT):
            return httpx.Response(599, json={"error": "not this test's host"})
        if request.headers.get("a2a-version") != "1.0":
            return httpx.Response(400, json={"error": {"code": 400, "status": "INVALID_ARGUMENT",
                                                        "message": "A2A version not supported"}})
        path = url[len(AGENT):]
        if path == "/.well-known/agent-card.json" and request.method == "GET":
            return httpx.Response(self.card_status, json=self.card_body)
        if path == "/a2a/rest/message:send" and request.method == "POST":
            return self._send(request, body)
        if path.startswith("/a2a/rest/tasks/") and request.method == "GET":
            return self._get(request, path.rsplit("/", 1)[1])
        return httpx.Response(404, json={"error": {"code": 404, "status": "NOT_FOUND"}})

    def _token(self, request: httpx.Request) -> httpx.Response:
        want = "Basic " + base64.b64encode(f"{CLIENT_ID}:{SECRET}".encode()).decode()
        form = parse_qs(request.content.decode())
        if request.headers.get("authorization") != want or form.get("grant_type") != ["client_credentials"]:
            return httpx.Response(400, json={"error": "invalid_client"})
        scope = form["scope"][0]
        n = self.tokens_issued[scope] = self.tokens_issued.get(scope, 0) + 1
        tok = f"cc-{scope.rsplit('/', 1)[1]}-{n}-{uuid.uuid4().hex[:6]}"
        self.issued[tok] = scope
        return httpx.Response(200, json={"access_token": tok, "expires_in": self.expires_in,
                                         "token_type": "Bearer"})

    def _door(self, request: httpx.Request, scope: str, user: bool) -> httpx.Response | dict[str, Any] | None:
        auth = request.headers.get("authorization", "")
        tok = auth.removeprefix("Bearer ")
        if not tok or tok not in self.issued or tok in self.revoked:
            return httpx.Response(401, json={"error": "not_signed_in"})
        if self.issued[tok] != f"{RESOURCE}/{scope}":
            return httpx.Response(403, json={"error": "missing_scope", "message": "wrong scope"})
        if not user:
            return None
        ut = request.headers.get("x-user-authorization", "").removeprefix("Bearer ")
        if not ut:
            return httpx.Response(403, json={"error": "no_user", "message": "no user token"})
        return jwt.decode(ut, options={"verify_signature": False})

    def _send(self, request: httpx.Request, body: Any) -> httpx.Response:
        msg = body["message"]
        data = from_wire(msg["parts"][0]["data"])        # camelCase on the wire, as the agent reads it
        if "taskId" in msg:                                       # a decision
            return self._decide(request, msg, data)
        return self._open(request, msg, data)

    def _decide(self, request: httpx.Request, msg: dict[str, Any], data: Any) -> httpx.Response:
        """A planner's sign-off on a waiting task, with every refusal the agent gives."""
        claims = self._door(request, "review.sign", user=True)
        if isinstance(claims, httpx.Response):
            return claims
        t = self.tasks.get(msg["taskId"])
        if t is None:
            return httpx.Response(404, json={"error": {"code": 404, "status": "NOT_FOUND"}})
        if PLANNER not in (claims.get("cognito:groups") or []):
            return httpx.Response(403, json={"error": "not_a_planner", "message": "not a planner"})
        if claims["sub"] == t["metadata"]["requestedBy"]:
            return httpx.Response(403, json={"error": "four_eyes", "message": "requester"})
        if t["status"]["state"] != STATE["input_required"]:
            return httpx.Response(400, json={"error": {
                "code": 400, "status": "FAILED_PRECONDITION",
                "message": f"Task {t['id']} is in terminal state: {t['status']['state']}"}})
        from demand_agent.contracts import PlannerDecision
        d = PlannerDecision.model_validate(data)
        art = t["artifacts"][0]["parts"][0]["data"]
        art["signOff"] = {"decision": d.decision, "by": claims["sub"], "comment": d.comment,
                           "at": "2026-12-17T10:02:00Z"}
        t = self._task(t["id"], "completed", text="Signed off by a demand planner.", artifact=art)
        return httpx.Response(200, json={"task": t})

    def _open(self, request: httpx.Request, msg: dict[str, Any], data: Any) -> httpx.Response:
        """A new review request: refused, a duplicate, or a new task that replaces waiting ones."""
        claims = self._door(request, "review.request", user=True)
        if isinstance(claims, httpx.Response):
            return claims
        from demand_agent.contracts import ReviewRequest
        req = ReviewRequest.model_validate(data)                  # the agent's own model, strict
        tid = str(uuid.uuid4())
        meta = {"traceId": req.trace_id, "seriesId": req.series_id, "period": req.period,
                "requestedBy": claims["sub"]}
        waits = []
        for other in list(self.tasks.values()):
            m = other["metadata"]
            if (m["seriesId"], m["period"]) != (req.series_id, req.period):
                continue
            if other["status"]["state"] in (STATE["submitted"], STATE["working"]):
                t = self._task(tid, "rejected", meta=meta,
                               data=self.refusal("duplicate", review_id=other["id"]))
                return httpx.Response(200, json={"task": t})
            if other["status"]["state"] == STATE["input_required"]:
                waits.append(other["id"])
        if req.series_id in self.refuse_now:
            t = self._task(tid, "rejected", meta=meta, data=self.refusal(self.refuse_now[req.series_id]))
        else:
            t = self._task(tid, "submitted", meta=meta)
            t["history"] = [{"messageId": msg["messageId"], "role": "ROLE_USER", "taskId": tid,
                             "parts": [{"data": floats(data), "mediaType": "application/json"}]}]
            for old in waits:                                     # replaced in the same write
                self._task(old, "canceled", text=REPLACED)["metadata"]["replacedBy"] = tid
        return httpx.Response(200, json={"task": t})

    def _get(self, request: httpx.Request, tid: str) -> httpx.Response:
        refused = self._door(request, "review.read", user=False)
        if isinstance(refused, httpx.Response):
            return refused
        t = self.tasks.get(tid)
        if t is None:
            return httpx.Response(404, json={"error": {"code": 404, "status": "NOT_FOUND",
                                                       "message": "Task not found"}})
        s = t["status"]["state"]
        series = t["metadata"]["seriesId"]
        if self.auto and s == STATE["submitted"]:
            if series in self.refuse_late:                          # data refusals come later
                t = self.advance(tid, "rejected", data=self.refusal(self.refuse_late[series]),
                                 text="")
            else:
                t = self.advance(tid, "working")
        elif self.auto and s == STATE["working"]:
            t = self.advance(tid, "input_required")
        return httpx.Response(200, json=t)


def agent_for(fake: FakeAgent, clock: Any = time.time) -> Any:
    """A ``DemandAgent`` wired to the fake, with its own client-credentials cache."""
    from agentic_reporting.core.demand_review.client import AppClient, ClientCredentials, DemandAgent
    http = httpx.Client(transport=fake.transport())
    tokens = ClientCredentials(AppClient(TOKEN_URL, CLIENT_ID, SECRET, RESOURCE), http, clock=clock)
    return DemandAgent(AGENT, tokens, http, clock=clock)


# --- the fake speaks the saved wire format -----------------------------------------------------

def test_the_fake_card_has_the_sdk_card_shape() -> None:
    c = card()
    for key in ("name", "supportedInterfaces", "capabilities", "securitySchemes", "skills",
                "defaultInputModes", "defaultOutputModes"):
        assert key in c
    assert {i["protocolBinding"] for i in c["supportedInterfaces"]} == {"JSONRPC", "HTTP+JSON"}


def test_send_answers_a_task_and_get_answers_the_task_itself() -> None:
    fake = FakeAgent()
    agent = agent_for(fake)
    from agentic_reporting.core.demand_review.contract import ReviewRequest
    t = agent.send(ReviewRequest(series_id="total", period="2013-06", trace_id="t" * 12),
                   user_token("asha"))
    assert set(t) >= {"id", "contextId", "status", "history", "metadata"}
    assert t["status"]["state"] == "TASK_STATE_SUBMITTED"
    t2 = agent.get(t["id"])                    # the REST GET answers the task itself, no wrapper
    assert "task" not in t2 and t2["status"]["state"] == "TASK_STATE_WORKING"
    assert t2["status"]["message"]["parts"] == [{"text": "Re-testing model 3 of 8: auto_ets"}]
    t3 = agent.get(t["id"])
    data = from_wire(t3["artifacts"][0]["parts"][0]["data"])
    assert t3["artifacts"][0]["name"] == "forecast-review"
    assert isinstance(data["record"]["band_level"], float)      # Struct: every number a float
    assert t3["metadata"] == {"traceId": "t" * 12, "seriesId": "total", "period": "2013-06",
                              "requestedBy": "asha"}


def test_a_message_to_a_finished_task_is_a_400_failed_precondition() -> None:
    fake = FakeAgent()
    agent = agent_for(fake)
    from agentic_reporting.core.demand_review.contract import PlannerDecision, ReviewRequest
    from agentic_reporting.core.demand_review.errors import AgentRefused
    t = agent.send(ReviewRequest(series_id="total", period="2013-06", trace_id="t" * 12),
                   user_token("asha"))
    agent.get(t["id"])
    agent.get(t["id"])
    done = agent.decide(t["id"], PlannerDecision(decision="approve"), user_token("ravi", [PLANNER]))
    assert done["status"]["state"] == "TASK_STATE_COMPLETED"
    with pytest.raises(AgentRefused) as e:
        agent.decide(t["id"], PlannerDecision(decision="approve"), user_token("ravi", [PLANNER]))
    assert (e.value.status, e.value.code) == (400, "finished")


def test_a_new_request_follows_the_agents_rules_for_the_older_review() -> None:
    """Running: a duplicate pointing to it. Waiting: replaced (CANCELED). Finished: stands aside."""
    fake = FakeAgent()
    agent = agent_for(fake)
    from agentic_reporting.core.demand_review.contract import ReviewRequest

    def ask() -> dict[str, Any]:
        return agent.send(ReviewRequest(series_id="total", period="2013-06", trace_id="t" * 12),
                          user_token("asha"))

    first = ask()
    refused = ask()
    assert refused["status"]["state"] == "TASK_STATE_REJECTED"
    assert from_wire(refused["status"]["message"]["parts"][0]["data"])["review_id"] == first["id"]
    fake.advance(first["id"], "input_required")
    second = ask()
    assert second["status"]["state"] == "TASK_STATE_SUBMITTED"
    old = fake.tasks[first["id"]]
    assert old["status"]["state"] == "TASK_STATE_CANCELED"
    assert old["status"]["message"]["parts"] == [{"text": REPLACED}]
    assert old["metadata"]["replacedBy"] == second["id"]
    fake.advance(second["id"], "completed")
    done = fake.tasks[second["id"]]
    assert done["status"]["message"]["parts"] == [{"text": DONE}]
    assert from_wire(done["artifacts"][0]["parts"][0]["data"])["sign_off"] is None
    third = ask()
    assert third["status"]["state"] == "TASK_STATE_SUBMITTED"
    assert fake.tasks[second["id"]]["status"]["state"] == "TASK_STATE_COMPLETED"


def test_the_fake_says_what_the_agent_says() -> None:
    pytest.importorskip("a2a")
    pytest.importorskip("pandas")
    from demand_agent.taskstore import REPLACED as AGENT_REPLACED
    from demand_agent.worker import DONE as AGENT_DONE
    assert (DONE, REPLACED) == (AGENT_DONE, AGENT_REPLACED)
