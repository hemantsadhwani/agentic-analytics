"""The FastAPI agent service (ADR-0029), offline: the HTTP contract, the token check done
inside the service, the guards, the stream, and parity with the Lambda handlers.

What is proved here:

* the same request gives the same answer through the FastAPI service and through the old
  Lambda handler (``demo_api.route``): the HTTP edge changed, the product did not;
* every token is verified inside the service with a real RS256 signature: a valid access
  token is accepted; an ID token, another app's token, another issuer, an expired token,
  a token signed by another key, an unsigned token and no token are all 401;
* who you are comes only from the token: a forged "user" field is ignored, and user B
  cannot read user A's thread (the isolation tests of the web gate, through FastAPI);
* the CloudFront secret is checked first (403), the body cap holds (413), bad shapes are
  400 with the one error shape, unknown routes are 404;
* the stream sends "accepted", then the checked answer, and the answer is the same as the
  plain route's;
* the chat core runs on ONE thread per process (it holds SQLite handles).

Fakes only: the fake model, moto for DynamoDB and S3, a throwaway RSA key. No network.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

import pytest

pytest.importorskip("fastapi")
jwt = pytest.importorskip("jwt")
pytest.importorskip("cryptography")
pytest.importorskip("langgraph")
pytest.importorskip("moto")

from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from session_helpers import Q_CANADA  # noqa: E402
from test_web_api import (  # noqa: E402,F401  (pytest fixtures)
    ASHA_SUB,
    ISSUER,
    RAVI_SUB,
    StubInvoker,
    aws,
    chat_app,
    make_web,
)

from agentic_reporting.api import demo_api, service  # noqa: E402
from agentic_reporting.core.tokens import TokenVerifier, bearer  # noqa: E402

CLIENT = "testclient123"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def token(sub: str = ASHA_SUB, username: str = "asha", groups: list[str] | None = None,
          key: Any = KEY, **over: Any) -> str:
    """A Cognito-shaped access token, signed RS256."""
    now = int(time.time())
    claims = {"sub": sub, "iss": ISSUER, "client_id": CLIENT, "token_use": "access",
              "scope": "openid email", "auth_time": now, "iat": now, "exp": now + 3600,
              "jti": "j-1", "username": username, "version": 2,
              "cognito:groups": ["approver"] if groups is None else groups}
    claims.update(over)
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, key, algorithm="RS256",
                      headers={"kid": "test"})


ASHA_T = "Bearer " + token()
RAVI_T = "Bearer " + token(RAVI_SUB, "ravi", groups=[])


@pytest.fixture
def verifier() -> TokenVerifier:
    return TokenVerifier(ISSUER, CLIENT, key_for=lambda _t: KEY.public_key())


@pytest.fixture
def web(tmp_path, aws):  # noqa: F811
    return make_web(tmp_path)


@pytest.fixture
def client(chat_app, web, verifier, monkeypatch):  # noqa: F811
    monkeypatch.delenv("ORIGIN_SECRET", raising=False)
    api = service.create_app(get_app=lambda: chat_app, get_web=lambda: web, verifier=verifier)
    with TestClient(api) as c:
        yield c


def me(client: TestClient, method: str, path: str, auth: str | None = ASHA_T, **kw: Any):
    headers = {"authorization": auth} if auth else {}
    return client.request(method, path, headers=headers, **kw)


# --- the contract --------------------------------------------------------------------------------

def test_liveness_health_and_the_published_contract(client):
    assert client.get("/healthz").json() == {"ok": True}
    h = client.get("/api/health")
    assert h.status_code == 200 and h.json()["ok"] is True and h.headers["cache-control"] == "no-store"
    paths = client.get("/openapi.json").json()["paths"]
    for p in ("/api/ask", "/api/ask/stream", "/api/me/ask", "/api/me/threads/{thread}",
              "/api/reports/run", "/api/reports/{thread}/decision"):
        assert p in paths, p
    assert "AskRequest" in client.get("/openapi.json").json()["components"]["schemas"]


def test_same_answer_as_the_lambda_handler(client, chat_app):  # noqa: F811
    """The HTTP edge changed, the product did not: one question through both doors."""
    via_service = client.post("/api/ask", json={"question": Q_CANADA})
    event = {"rawPath": "/api/ask", "requestContext": {"http": {"method": "POST"}},
             "headers": {}, "body": json.dumps({"question": Q_CANADA})}
    via_lambda = demo_api.route(event, lambda: chat_app)
    a, b = via_service.json(), json.loads(via_lambda["body"])
    assert via_service.status_code == via_lambda["statusCode"] == 200
    for d in (a, b):
        d.pop("latency_ms", None)
    assert a == b and a["status"] == "answered" and a["route"] == "sql"


def test_bad_input_gets_one_error_shape(client):
    for body in ({}, {"question": 5}, ["not", "an", "object"], {"question": "hi", "metric": 7}):
        r = client.post("/api/ask", json=body)
        assert r.status_code == 400 and r.json()["error"] == "bad_request", body
    assert client.post("/api/ask", json={"question": ""}).status_code == 400       # the core's rule
    assert client.post("/api/ask", json={"question": "x" * 5000}).status_code == 413
    r = client.post("/api/ask", content="not json", headers={"content-type": "application/json"})
    assert r.status_code == 400
    assert client.get("/api/nothing").json() == {"error": "not_found"}
    assert client.get("/api/ask").status_code == 404                               # wrong method


def test_the_cloudfront_secret_is_checked_first(client, monkeypatch):
    monkeypatch.setenv("ORIGIN_SECRET", "s3cret")
    assert client.get("/api/health").status_code == 403
    assert me(client, "GET", "/api/me/threads").status_code == 403    # before the token
    assert client.get("/api/health", headers={"x-origin-verify": "s3cret"}).status_code == 200
    assert client.get("/healthz").status_code == 200                    # liveness is not /api


def test_stream_sends_accepted_then_the_same_checked_answer(client):
    with client.stream("POST", "/api/ask/stream", json={"question": Q_CANADA}) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        text = "".join(r.iter_text())
    events = [blk for blk in text.split("\n\n") if blk.startswith("event:")]
    names = [blk.split("\n")[0].removeprefix("event: ") for blk in events]
    assert names == ["accepted", "answer"]
    answer = json.loads(events[1].split("\n", 1)[1].removeprefix("data: "))
    plain = client.post("/api/ask", json={"question": Q_CANADA}).json()
    assert answer["http_status"] == 200 and answer["text"] == plain["text"]
    assert answer["check"] == plain["check"] and answer["status"] == "answered"


def test_stream_reports_a_refusal_as_an_error_event(client, chat_app):  # noqa: F811
    chat_app.enabled = False
    with client.stream("POST", "/api/ask/stream", json={"question": Q_CANADA}) as r:
        text = "".join(r.iter_text())
    assert "event: error" in text and '"http_status": 503' in text


# --- the token, verified inside the service --------------------------------------------------------

@pytest.mark.parametrize("auth", [
    None,
    "Bearer " + token(token_use="id"),                     # an ID token, same issuer and key
    "Bearer " + token(client_id="another-app"),
    "Bearer " + token(iss=ISSUER + "X"),
    "Bearer " + token(exp=int(time.time()) - 3600, iat=int(time.time()) - 7200),
    "Bearer " + token(key=OTHER_KEY),                      # signed by someone else
    "Bearer " + jwt.encode({"sub": ASHA_SUB, "iss": ISSUER, "client_id": CLIENT,
                            "token_use": "access", "exp": int(time.time()) + 60,
                            "iat": int(time.time())}, None, algorithm="none"),
    "Bearer not.a.token",
])
def test_every_bad_token_is_401(client, auth):
    r = me(client, "GET", "/api/me/threads", auth=auth)
    assert r.status_code == 401 and r.json()["error"] == "not_signed_in"


def test_a_valid_access_token_signs_you_in(client):
    r = me(client, "GET", "/api/me/threads")
    assert r.status_code == 200 and r.json() == {"threads": []}


def test_no_verifier_means_401_and_no_web_means_503(chat_app, web, verifier):  # noqa: F811
    with TestClient(service.create_app(lambda: chat_app, lambda: web, verifier=None)) as c:
        assert me(c, "GET", "/api/me/threads").status_code == 401
    with TestClient(service.create_app(lambda: chat_app, lambda: None, verifier=verifier)) as c:
        r = me(c, "GET", "/api/me/threads")
        assert r.status_code == 503 and r.json()["error"] == "not_set_up"


def test_bearer_parsing():
    assert bearer("Bearer abc") == "abc" and bearer("bearer  abc ") == "abc" and bearer("abc") == "abc"
    assert bearer(None) is None and bearer("  ") is None and bearer("Bearer ") is None


# --- isolation, through FastAPI ---------------------------------------------------------------------

def test_your_chat_your_thread_and_a_forged_user_is_ignored(client):
    r = me(client, "POST", "/api/me/ask", json={"message": Q_CANADA, "user": RAVI_SUB})
    assert r.status_code == 200 and r.json()["answer"]["status"] == "answered"
    thread = r.json()["thread"]
    mine = me(client, "GET", f"/api/me/threads/{thread}")
    assert mine.status_code == 200 and mine.json()["turns"][0]["message"] == Q_CANADA
    theirs = me(client, "GET", f"/api/me/threads/{thread}", auth=RAVI_T)
    assert theirs.status_code == 404                        # same answer as a made-up id
    assert me(client, "GET", "/api/me/threads", auth=RAVI_T).json() == {"threads": []}


def test_a_report_run_is_queued_with_the_token_user(client, web):
    skill = web.skills()[0]
    r = me(client, "POST", "/api/reports/run", json={"skill": skill})
    assert r.status_code == 202 and r.json()["status"] == "queued"
    assert web.invoke.calls and web.invoke.calls[0]["thread"] == r.json()["thread"]
    assert me(client, "POST", "/api/reports/run", json={"skill": "nope"}).status_code == 400


# --- the chat core's one thread ----------------------------------------------------------------------

def test_the_chat_core_runs_on_one_thread(chat_app, web, verifier):  # noqa: F811
    seen: set[str] = set()
    real = chat_app.ask

    def spy(body: dict[str, Any]) -> Any:
        seen.add(threading.current_thread().name)
        return real(body)

    chat_app.ask = spy
    with TestClient(service.create_app(lambda: chat_app, lambda: web, verifier=verifier)) as c:
        for _ in range(3):
            assert c.post("/api/ask", json={"question": Q_CANADA}).status_code == 200
    assert len(seen) == 1 and next(iter(seen)).startswith("chat-core")
