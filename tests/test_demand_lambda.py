"""The front door as a Lambda function (``demand_agent/lambda_front.py``, ADR-0036).

Function URL events (payload 2.0) are built by hand and handed to ``handle`` with injected
``Deps`` (SQLite store, a recording hand-off, local sign-in). No AWS: ``lambda_dispatch`` gets a
fake Lambda client.
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import anyio
import pytest
from demand_helpers import Kit, message, request_part, rpc

from demand_agent import lambda_front
from demand_agent.config import REQUIRED, Settings
from demand_agent.door import CARD_PATH, MAX_BODY

ROOT = Path(__file__).resolve().parent.parent
DOMAIN = "abc123.lambda-url.ap-south-1.on.aws"


def event(method: str, path: str, *, headers: dict[str, str] | None = None,
          body: Any = None, b64: bool = False, query: str = "") -> dict[str, Any]:
    raw = body if isinstance(body, str | bytes) or body is None else json.dumps(body)
    if isinstance(raw, bytes):
        raw = raw.decode("latin-1")
    e: dict[str, Any] = {
        "version": "2.0", "routeKey": "$default", "rawPath": path, "rawQueryString": query,
        "headers": {"content-type": "application/json", **(headers or {})},
        "requestContext": {"domainName": DOMAIN, "http": {"method": method, "path": path,
                                                         "sourceIp": "203.0.113.9"}},
        "isBase64Encoded": b64}
    if raw is not None:
        e["body"] = base64.b64encode(raw.encode("latin-1")).decode() if b64 else raw
    return e


def handle(e: dict[str, Any], deps) -> dict[str, Any]:
    return anyio.run(lambda_front.handle, e, deps)


@pytest.fixture
def kit() -> Kit:
    return Kit()


def headers(kit: Kit, **kw: Any) -> dict[str, str]:
    return {k.lower(): v for k, v in kit.headers(**kw).items()}


# --- the card and the address --------------------------------------------------------------------

def test_the_card_is_served_at_the_function_urls_own_address(kit) -> None:
    out = handle(event("GET", CARD_PATH, headers={"host": "evil.example"}), kit.deps())
    assert out["statusCode"] == 200 and out["isBase64Encoded"] is False
    card = json.loads(out["body"])
    assert {i["url"] for i in card["supportedInterfaces"]} == {f"https://{DOMAIN}"}
    assert out["headers"]["cache-control"] == "public, max-age=300"


def test_the_scope_takes_the_host_from_aws_never_from_the_caller() -> None:
    e = event("POST", "/", headers={"Host": "evil.example", "Content-Length": "999",
                                    "X-Other": "kept"}, body="{}")
    scope = lambda_front.to_scope(e, b"{}")
    hosts = [v for k, v in scope["headers"] if k == b"host"]
    assert hosts == [DOMAIN.encode()]
    assert [v for k, v in scope["headers"] if k == b"content-length"] == [b"2"]
    assert (b"x-other", b"kept") in scope["headers"]
    assert scope["scheme"] == "https" and scope["server"] == (DOMAIN, 443)
    assert scope["client"] == ("203.0.113.9", 0) and scope["method"] == "POST"


# --- refused before the app is built ---------------------------------------------------------

@pytest.fixture
def no_app(monkeypatch):
    def never(deps):
        raise AssertionError("the app must not be built for this event")
    monkeypatch.setattr(lambda_front, "build_app", never)


@pytest.mark.parametrize(("method", "path"), [("GET", "/admin"), ("GET", "/"),
                                              ("POST", "/message:stream"), ("DELETE", "/tasks/x")])
def test_an_unknown_path_is_404_before_the_app_is_built(kit, no_app, method, path) -> None:
    out = handle(event(method, path), kit.deps())
    assert out["statusCode"] == 404 and json.loads(out["body"])["error"] == "not_found"


@pytest.mark.parametrize("b64", [False, True])
def test_a_body_over_the_limit_is_413_before_the_app_is_built(kit, no_app, b64) -> None:
    out = handle(event("POST", "/", headers=headers(kit), body="x" * (MAX_BODY + 1), b64=b64),
                 kit.deps())
    assert out["statusCode"] == 413 and json.loads(out["body"])["error"] == "too_large"


def test_the_door_still_checks_tokens_on_lambda(kit) -> None:
    out = handle(event("POST", "/message:send", body={"message": message(request_part())}),
                 kit.deps())
    assert out["statusCode"] == 401
    assert out["headers"]["www-authenticate"].startswith("Bearer")
    assert kit.dispatched == [] and kit.snapshot() == []


# --- opening a review: store, hand off, then answer ----------------------------------------------

class Order:
    """Records the hand-off and the start of the answer, in the order they happen."""

    def __init__(self, kit: Kit) -> None:
        self.kit, self.seen = kit, []

    def dispatch(self, task_id: str, trace_id: str) -> None:
        task = self.kit.store.load(task_id)
        self.seen.append(("dispatch", task_id, trace_id,
                          task.status.state if task is not None else None))

    def wrap(self, real):
        def build(deps):
            app = real(deps)

            async def outer(scope, receive, send):
                async def spy(msg):
                    if msg["type"] == "http.response.start":
                        self.seen.append(("answer", msg["status"]))
                    await send(msg)
                await app(scope, receive, spy)
            return outer
        return build


@pytest.mark.parametrize("b64", [False, True])
def test_an_open_is_stored_and_handed_off_once_before_the_answer(kit, monkeypatch, b64) -> None:
    from a2a.types import TaskState
    order = Order(kit)
    monkeypatch.setattr(lambda_front, "build_app", order.wrap(lambda_front.build_app))
    out = handle(event("POST", "/message:send", headers=headers(kit), b64=b64,
                       body={"message": message(request_part(trace="trace-lambda-0001"))}),
                 kit.deps(dispatch=order.dispatch))
    assert out["statusCode"] == 200, out["body"]
    task = json.loads(out["body"])["task"]
    assert task["status"]["state"] == "TASK_STATE_SUBMITTED"
    assert order.seen == [("dispatch", task["id"], "trace-lambda-0001",
                           TaskState.TASK_STATE_SUBMITTED), ("answer", 200)]


def test_the_json_rpc_binding_works_through_the_function_url(kit) -> None:
    out = handle(event("POST", "/", headers=headers(kit),
                       body=rpc("SendMessage", {"message": message(request_part())})), kit.deps())
    assert out["statusCode"] == 200
    assert json.loads(out["body"])["result"]["task"]["status"]["state"] == "TASK_STATE_SUBMITTED"
    assert len(kit.dispatched) == 1


def test_a_failed_hand_off_leaves_the_task_failed_and_still_answers(kit) -> None:
    def broken(task_id: str, trace_id: str) -> None:
        raise RuntimeError("Lambda said no")

    out = handle(event("POST", "/message:send", headers=headers(kit),
                       body={"message": message(request_part())}), kit.deps(dispatch=broken))
    assert out["statusCode"] == 200
    task = json.loads(out["body"])["task"]
    assert task["status"]["state"] == "TASK_STATE_FAILED"
    text = task["status"]["message"]["parts"][0]["text"]
    assert "could not be started" in text and "Lambda said no" not in text
    stored = kit.store.load(task["id"])
    from a2a.types import TaskState
    assert stored.status.state == TaskState.TASK_STATE_FAILED
    assert stored.status.message.parts[0].text == text


def test_a_read_through_the_function_url(kit) -> None:
    handle(event("POST", "/message:send", headers=headers(kit),
                 body={"message": message(request_part())}), kit.deps())
    task_id = kit.dispatched[0][0]
    out = handle(event("GET", f"/tasks/{task_id}", headers=headers(kit, user=None)), kit.deps())
    assert out["statusCode"] == 200 and json.loads(out["body"])["id"] == task_id
    listed = handle(event("GET", "/tasks", headers=headers(kit, user=None), query="pageSize=1"),
                    kit.deps())
    assert [t["id"] for t in json.loads(listed["body"])["tasks"]] == [task_id]


# --- the worker hand-off ---------------------------------------------------------------------

class FakeLambda:
    def __init__(self, status: int = 202, error: Exception | None = None) -> None:
        self.status, self.error, self.calls = status, error, []

    def invoke(self, **kw: Any) -> dict[str, Any]:
        self.calls.append(kw)
        if self.error:
            raise self.error
        return {"StatusCode": self.status}


def test_lambda_dispatch_starts_the_worker_asynchronously() -> None:
    client = FakeLambda()
    lambda_front.lambda_dispatch("aref-dev-demand-worker", client)("t-1", "trace-0001")
    (call,) = client.calls
    assert call["FunctionName"] == "aref-dev-demand-worker" and call["InvocationType"] == "Event"
    assert json.loads(call["Payload"]) == {"task_id": "t-1", "trace_id": "trace-0001"}


@pytest.mark.parametrize("status", [200, 204, 400, None])
def test_lambda_dispatch_raises_unless_aws_answers_202(status) -> None:
    with pytest.raises(RuntimeError, match="the worker was not started"):
        lambda_front.lambda_dispatch("w", FakeLambda(status=status))("t-1", "trace")


def test_lambda_dispatch_lets_a_client_error_surface() -> None:
    with pytest.raises(ConnectionError):
        lambda_front.lambda_dispatch("w", FakeLambda(error=ConnectionError("down")))("t", "x")


# --- settings: sign-in cannot be switched off -------------------------------------------------

ENV = {"DEMAND_TABLE": "aref-dev-demand", "DEMAND_WORKER_FUNCTION": "aref-dev-demand-worker",
       "AUTH_ISSUER": "https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_x/",
       "AUTH_CLIENT_ID": "web", "DEMAND_AGENT_CLIENT_ID": "agent",
       "DEMAND_RESOURCE": "aref-dev-demand", "DEMAND_TOKEN_URL": "https://auth.example/oauth2/token"}


@pytest.fixture
def env(monkeypatch):
    for k in (*REQUIRED, "DEMAND_DAILY_CAP"):
        monkeypatch.delenv(k, raising=False)
    for k, val in ENV.items():
        monkeypatch.setenv(k, val)
    return monkeypatch


def test_settings_from_a_full_environment(env) -> None:
    s = Settings.from_env()
    assert s.issuer == ENV["AUTH_ISSUER"].rstrip("/") and s.daily_cap == 40
    assert s.scope("review.read") == "aref-dev-demand/review.read"
    env.setenv("DEMAND_DAILY_CAP", "7")
    assert Settings.from_env().daily_cap == 7


@pytest.mark.parametrize("missing", REQUIRED)
@pytest.mark.parametrize("how", ["unset", "blank"])
def test_settings_refuse_to_start_without_any_sign_in_setting(env, missing, how) -> None:
    if how == "unset":
        env.delenv(missing)
    else:
        env.setenv(missing, "   ")
    with pytest.raises(RuntimeError, match=missing):
        Settings.from_env()


def test_a_negative_daily_cap_refuses_to_start(env) -> None:
    env.setenv("DEMAND_DAILY_CAP", "-1")
    with pytest.raises(RuntimeError, match="DEMAND_DAILY_CAP"):
        Settings.from_env()


def test_the_handler_refuses_to_run_without_sign_in_settings(env, monkeypatch) -> None:
    env.delenv("AUTH_ISSUER")
    monkeypatch.setattr(lambda_front, "_DEPS", None)
    with pytest.raises(RuntimeError, match="AUTH_ISSUER"):
        lambda_front.handler(event("GET", CARD_PATH))
    assert lambda_front._DEPS is None


def test_cloud_deps_are_built_once_from_the_environment(env, monkeypatch) -> None:
    monkeypatch.setattr(lambda_front, "_DEPS", None)
    d = lambda_front.cloud_deps()
    assert lambda_front.cloud_deps() is d
    assert d.store.table.table == ENV["DEMAND_TABLE"] and d.store.table._client is None
    assert d.signin.agent.client_id == "agent" and d.signin.user.client_id == "web"
    assert d.signin.resource == "aref-dev-demand" and d.token_url == ENV["DEMAND_TOKEN_URL"]


def test_nothing_is_built_at_import() -> None:
    code = ("import os\n"
            "for k in list(os.environ):\n"
            "    if k.startswith(('DEMAND_', 'AUTH_')): del os.environ[k]\n"
            "import demand_agent.lambda_front as f\n"
            "print(f._DEPS is None)\n")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                         encoding="utf-8", timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "True"


# --- the path is percent-decoded, as a web server hands it to an ASGI app ----------------------------

def test_an_encoded_path_is_decoded_like_under_a_web_server() -> None:
    from demand_agent.lambda_front import path_of, to_scope
    event = {"rawPath": "/message%3Asend", "requestContext": {"http": {"method": "POST"}}}
    assert path_of(event) == "/message:send"
    scope = to_scope(event, b"")
    assert scope["path"] == "/message:send" and scope["raw_path"] == b"/message%3Asend"


def test_an_encoded_slash_cannot_smuggle_a_second_segment() -> None:
    from demand_agent.door import route_of
    from demand_agent.lambda_front import path_of
    path = path_of({"rawPath": "/tasks/abc%2F..%2Fother"})
    assert path == "/tasks/abc/../other" and route_of("GET", path) is None
