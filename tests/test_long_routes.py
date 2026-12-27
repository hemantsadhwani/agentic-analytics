"""Long investigations over HTTP (ADR-0049), through FastAPI: off they do not exist; on, who asks
comes only from the token, and every refusal has the service's shape. Offline."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("fastapi")
jwt = pytest.importorskip("jwt")
pytest.importorskip("cryptography")

from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from investigate_helpers import AW  # noqa: E402
from long_helpers import FALL, ROOT, World, remember_queries  # noqa: E402

from agentic_reporting import service  # noqa: E402
from agentic_reporting.chat import get_providers  # noqa: E402
from agentic_reporting.ratelimit import MemoryRateLimiter  # noqa: E402
from agentic_reporting.tokens import TokenVerifier  # noqa: E402

pytestmark = [pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite"),
              pytest.mark.filterwarnings("ignore::UserWarning")]
ISSUER, CLIENT = "https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_TEST", "webclient"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
LONG_PATHS = ["/api/me/long", "/api/me/long/{job}", "/api/me/long/{job}/cancel",
              "/api/me/long/{job}/decision", "/api/me/cases", "/api/me/cases/{case}"]


@pytest.fixture(autouse=True, scope="module")
def _quick() -> Any:
    with pytest.MonkeyPatch.context() as patch:
        remember_queries(patch)
        yield


def bearer(name: str, groups: list[str] | None = None) -> dict[str, str]:
    now = int(time.time())
    text = jwt.encode({"sub": name, "iss": ISSUER, "client_id": CLIENT, "token_use": "access", "iat": now,
                       "exp": now + 3600, "username": f"{name}-login", "cognito:groups": groups or []},
                      KEY, algorithm="RS256", headers={"kid": "t"})
    return {"authorization": f"Bearer {text}"}


def service_over(world: World, *, enabled: bool = True) -> TestClient:
    sql, answers = get_providers("fake", AW)
    app = SimpleNamespace(enabled=enabled, db=AW, sql_p=sql, ans_p=answers)
    web = SimpleNamespace(store=world.raw_store, limiter=MemoryRateLimiter(), desk=lambda: world.desk,
                          clock=world.clock, userinfo=None)
    verifier = TokenVerifier(ISSUER, CLIENT, key_for=lambda _t: KEY.public_key())
    return TestClient(service.create_app(get_app=lambda: app, get_web=lambda: web, verifier=verifier))


@pytest.fixture
def on(monkeypatch: Any) -> tuple[World, TestClient]:
    monkeypatch.setenv("LONG_INVESTIGATIONS", "1")
    world = World()
    return world, service_over(world)


@pytest.mark.parametrize("value", [None, "", "0", "true", "yes"])
def test_off_the_service_is_the_service_without_the_feature(monkeypatch: Any, value: str | None) -> None:
    if value is None:
        monkeypatch.delenv("LONG_INVESTIGATIONS", raising=False)
    else:
        monkeypatch.setenv("LONG_INVESTIGATIONS", value)
    world = World()
    client = service_over(world)
    assert not set(LONG_PATHS) & set(client.app.openapi()["paths"])
    unknown = client.get("/api/me/no-such-route", headers=bearer("asha"))
    for method, path in (("GET", "/api/me/long"), ("GET", "/api/me/long/x"), ("GET", "/api/me/cases"),
                         ("POST", "/api/me/long"), ("DELETE", "/api/me/cases/x")):
        answer = client.request(method, path, headers={**bearer("asha"), "content-length": "0"})
        assert (answer.status_code, answer.json()) == (404, unknown.json())
    assert world.raw_store._items == {}


@pytest.mark.parametrize(("value", "loaded"), [(None, False), ("1", True)])
def test_off_the_service_loads_nothing_of_the_feature(value: str | None, loaded: bool) -> None:
    """A cold start must not pay for what is off. In its own process: here everything is loaded."""
    code = ("import sys\n"
            "from agentic_reporting import service, web_api\n"
            "service.create_app(get_app=lambda: None, get_web=lambda: None, verifier=None)\n"
            "web = web_api.Web(web_api.WebStores(None, None, None), lambda payload: None)\n"
            "assert web.desk() is None or len(sys.argv) > 1\n"
            "print(*[m for m in sys.modules if m.startswith(('langgraph',"
            " 'agentic_reporting.long_investigation', 'agentic_reporting.routes.long'))])\n")
    if loaded:                                          # the desk itself needs AWS settings: only the service
        code = code.replace("assert web.desk() is None or len(sys.argv) > 1\n", "")
    env = {key: held for key, held in os.environ.items() if key != "LONG_INVESTIGATIONS"}
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, cwd=ROOT,
                          env=env | ({"LONG_INVESTIGATIONS": value} if value else {}))
    names = done.stdout.split()
    assert ("agentic_reporting.long_investigation.desk" in names) is loaded
    assert loaded or names == []


def test_off_the_web_gate_has_no_desk_and_the_chat_no_cases(monkeypatch: Any) -> None:
    from agentic_reporting.web_api import Web, WebStores
    monkeypatch.delenv("LONG_INVESTIGATIONS", raising=False)
    web = Web(WebStores(World().raw_store, None, None), lambda payload: None)
    app = SimpleNamespace(db=AW, sql_p=None, ans_p=None, docs=None, current_forecasts=lambda: None)
    assert web.desk() is None and web.deps(app).cases is None


def test_on_the_contract_names_every_route(on: Any) -> None:
    assert set(LONG_PATHS) <= set(on[1].app.openapi()["paths"])


def test_every_route_needs_a_sign_in(on: Any) -> None:
    for method, path in (("GET", "/api/me/long"), ("GET", "/api/me/long/x"), ("GET", "/api/me/cases"),
                         ("GET", "/api/me/cases/x"), ("DELETE", "/api/me/cases/x")):
        assert on[1].request(method, path).status_code == 401
    assert on[1].post("/api/me/long", json={"question": FALL}).status_code == 401
    assert on[1].post("/api/me/long/x/decision", json={"decision": "approve"}).status_code == 401


def test_from_the_question_to_the_approval_and_the_case(on: Any) -> None:
    world, client = on
    asha, ben = bearer("asha"), bearer("ben")
    body = client.post("/api/me/long", headers=asha, json={"question": FALL, "user": "zoe",
                                                          "owner": "u:zoe"})
    assert body.status_code == 202 and body.json()["status"] == "queued"
    job = body.json()["id"]
    assert [key for owner, kind, key in world.raw_store._items if owner == "u:asha" and kind == "long_job"]
    again = client.post("/api/me/long", headers=asha, json={"question": FALL})
    assert (again.status_code, again.json()["error"], again.json()["job"]) == (409, "one_at_a_time", job)
    assert client.get(f"/api/me/long/{job}", headers=ben).status_code == 404
    world.run(job)
    seen = client.get(f"/api/me/long/{job}", headers=ben).json()
    assert seen["can_decide"] and seen["answer"]["text"].startswith("Total sales fell from")
    assert client.get("/api/me/long", headers=ben).json()["to_decide"][0]["id"] == job
    mine = client.post(f"/api/me/long/{job}/decision", headers=asha, json={"decision": "approve"})
    assert mine.status_code == 403 and "approver" in mine.json()["message"]
    done = client.post(f"/api/me/long/{job}/decision", headers=ben, json={"decision": "approve"})
    assert done.status_code == 200 and done.json()["decision"]["what"] == "approve"
    world.run(job)
    case = client.get(f"/api/me/cases/{job}", headers=ben).json()
    assert case["place"] == "United Kingdom, by sales territory country" and case["mine"] is False
    assert client.delete(f"/api/me/cases/{job}", headers=ben).status_code == 404
    assert client.delete(f"/api/me/cases/{job}", headers=asha).json() == {"cases": []}
    assert client.get(f"/api/me/cases/{job}", headers=ben).status_code == 404


def test_a_foreign_id_and_a_made_up_id_get_the_same_bytes(on: Any) -> None:
    world, client = on
    job = client.post("/api/me/long", headers=bearer("asha"), json={"question": FALL}).json()["id"]
    for method, path, body in (("GET", "", None), ("POST", "/cancel", {}),
                               ("POST", "/decision", {"decision": "approve"})):
        answers = [client.request(method, f"/api/me/long/{name}{path}", headers=bearer("ben"), json=body)
                   for name in (job, "long-made-up")]
        assert answers[0].status_code == 404 and answers[0].content == answers[1].content


def test_roles_in_a_token_count_for_nothing(on: Any) -> None:
    world, client = on
    job = world.start("asha")
    world.run(job)
    forged = bearer("asha", ["approver"])                 # an old token, from before the role was taken
    answer = client.post(f"/api/me/long/{job}/decision", headers=forged, json={"decision": "approve"})
    assert answer.status_code == 403 and world.machine.waits(job)


def test_a_bad_question_a_paused_product_and_too_many_tries(on: Any, monkeypatch: Any) -> None:
    world, client = on
    asha = bearer("asha")
    assert client.post("/api/me/long", headers=asha, json={"question": "x" * 5000}).status_code in (400, 413)
    assert client.post("/api/me/long", headers=asha, json={"question": "a\u0000b"}).status_code == 400
    why = client.post("/api/me/long", headers=asha, json={"question": "What were sales in 2013?"})
    assert (why.status_code, why.json()["error"]) == (422, "not_a_why_question")
    paused = service_over(world, enabled=False).post("/api/me/long", headers=asha, json={"question": FALL})
    assert (paused.status_code, paused.json()["error"]) == (503, "paused")
    codes = [client.post("/api/me/long", headers=asha, json={"question": "Hello?"}).status_code
             for _ in range(21)]
    assert codes[-1] == 429 and world.machine.executions == {}


def test_a_desk_that_cannot_be_built_does_not_stop_the_chat(monkeypatch: pytest.MonkeyPatch) -> None:
    from agentic_reporting.long_investigation import wiring
    from agentic_reporting.web_api import Web, WebStores

    def broken(_web: Any) -> Any:
        raise RuntimeError("a setting is missing")

    monkeypatch.setenv("LONG_INVESTIGATIONS", "1")
    monkeypatch.setattr(wiring, "desk_from_web", broken)
    web = Web(WebStores(World().raw_store, None, None), lambda payload: None)
    sql, answers = get_providers("fake", AW)
    app = SimpleNamespace(db=AW, sql_p=sql, ans_p=answers, docs=None, current_forecasts=lambda: None)
    assert web.deps(app).cases is None
    with pytest.raises(RuntimeError):
        web.desk()
