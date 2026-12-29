"""The investigation hook and its wiring (ADR-0035), offline.

What is proved here:

* off by default: without ``INVESTIGATE_ENABLED=1`` AND the internal ``"investigate": True``
  flag, the public and the signed-in chat answer a "why" question exactly as before;
* the raw Lambda handlers strip that flag, and the service's ``/api/ask`` request model drops
  it, so a public caller can never start an investigation by adding it to the body;
* with both, the question goes to the investigation (route ``investigate``);
* the daily investigation cap (public counter, per-user counter) and the extra model calls
  charged to the existing daily budgets.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from investigate_helpers import AW, DEC, JUNE

from agentic_reporting.agents.sales_chat import chat
from agentic_reporting.api import demo_api
from agentic_reporting.api.demo_api import Demo, DemoSetup, MemoryBudget

pytestmark = pytest.mark.skipif(not AW.exists(), reason="needs samples/adventureworks.sqlite")


@pytest.fixture(autouse=True)
def quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    """No documents index (the standard plan still runs; the documents task finds nothing),
    no state store, the default caps."""
    monkeypatch.setattr(chat, "documents_for", lambda *a, **k: None)
    for var in ("INVESTIGATE_ENABLED", "INVESTIGATE_DAILY_MAX", "BUDGET_TABLE", "STATE_TABLE",
                "STATE_STORE", "PLANNER_MODEL"):
        monkeypatch.delenv(var, raising=False)


def demo(tmp_path: Path, calls: int = 100) -> Demo:
    return Demo(DemoSetup(AW, "fake", "fake", MemoryBudget(calls, 1.0)))


def comparable(body: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in body.items() if k not in ("latency_ms", "audit_hash", "ms")}


# --- off unless enabled AND flagged ------------------------------------------------------------

def test_the_chat_without_an_investigator_is_unchanged() -> None:
    sql_p, ans_p = chat.get_providers("fake", AW)
    a = chat.ask(DEC, AW, sql_p, ans_p)
    assert a.route != "investigate" and "investigation" not in a.to_dict()


@pytest.mark.parametrize("env, flag", [(None, False), (None, True), ("1", False), ("0", True)])
def test_the_public_chat_needs_both_the_switch_and_the_flag(tmp_path, monkeypatch, env, flag) -> None:
    if env is not None:
        monkeypatch.setenv("INVESTIGATE_ENABLED", env)
    d = demo(tmp_path)
    body: dict[str, Any] = {"question": DEC}
    if flag:
        body["investigate"] = True
    assert d.investigator(body) is None
    code, out = d.ask(body)
    assert code == 200 and out["route"] != "investigate" and "investigation" not in out


def test_switch_and_flag_together_run_an_investigation(tmp_path, monkeypatch) -> None:
    d = demo(tmp_path)
    before = d.ask({"question": DEC})[1]
    monkeypatch.setenv("INVESTIGATE_ENABLED", "1")
    assert comparable(d.ask({"question": DEC})[1]) == comparable(before)     # no flag: as before
    code, out = d.ask({"question": DEC, "investigate": True})
    assert code == 200 and out["route"] == "investigate" and out["status"] == "answered"
    inv = out["investigation"]
    assert inv["status"] in ("done", "partial") and inv["question"] == DEC
    assert out["text"].startswith("Data gap")                  # the code lines lead with the gap


def test_a_flag_that_is_not_exactly_true_is_ignored(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("INVESTIGATE_ENABLED", "1")
    d = demo(tmp_path)
    for v in ("true", 1, "1", [True], {"on": True}):
        assert d.investigator({"question": DEC, "investigate": v}) is None


# --- a public caller cannot set the flag -------------------------------------------------------

class Recorder:
    """A chat app that records what reached it."""

    enabled = True

    def __init__(self) -> None:
        self.bodies: list[dict[str, Any]] = []

    def ask(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        self.bodies.append(dict(body))
        return 200, {"status": "answered", "answer": "ok"}


def test_the_raw_lambda_route_strips_the_flag() -> None:
    app = Recorder()
    event = {"rawPath": "/api/ask", "requestContext": {"http": {"method": "POST"}},
             "headers": {"content-type": "application/json"}, "isBase64Encoded": False,
             "body": json.dumps({"question": DEC, "investigate": True})}
    demo_api.route(event, lambda: app)
    assert app.bodies and "investigate" not in app.bodies[0]


def test_the_service_ask_request_drops_the_flag() -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from agentic_reporting.api.service import create_app
    app = Recorder()
    with TestClient(create_app(get_app=lambda: app, get_web=lambda: None, verifier=None)) as c:
        for path in ("/api/ask", "/api/ask/stream"):
            r = c.post(path, json={"question": DEC, "investigate": True})
            assert r.status_code == 200, r.text
    assert len(app.bodies) == 2 and all("investigate" not in b for b in app.bodies)


# --- the daily cap and the budgets ------------------------------------------------------------

def test_the_public_daily_cap_refuses_the_next_investigation(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("INVESTIGATE_ENABLED", "1")
    monkeypatch.setenv("INVESTIGATE_DAILY_MAX", "1")
    d = demo(tmp_path)
    assert d.ask({"question": DEC, "investigate": True})[1]["route"] == "investigate"
    code, out = d.ask({"question": JUNE, "investigate": True})
    assert code == 200 and out["status"] == "limited" and "used up" in out["text"]
    assert "investigation" not in out
    assert d.investigation_counter().status()["calls"] == 1


def test_extra_model_calls_go_on_the_public_budget(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("INVESTIGATE_ENABLED", "1")
    charged: list[int] = []
    d = demo(tmp_path)
    monkeypatch.setattr(d.budget, "add_calls", charged.append)
    out = d.ask({"question": DEC, "investigate": True})[1]
    calls = out["investigation"]["model_calls"]
    assert charged == ([calls - 1] if calls > 1 else [])


def test_memory_budget_counts_added_calls() -> None:
    b = MemoryBudget(5, 1.0)
    assert b.admit()
    b.add_calls(3)
    assert b.status()["calls"] == 4


def test_dynamo_counter_uses_its_own_key() -> None:
    from test_demo_api import FakeDynamo
    fake = FakeDynamo()
    seen: list[dict] = []
    real = fake.update_item

    def spy(**kw: Any) -> None:
        seen.append(kw["Key"])
        real(**kw)
    fake.update_item = spy  # type: ignore[method-assign]
    demo_api.DynamoBudget("t", 5, 1e9, client=fake, key_prefix="investigate#").admit()
    assert seen and seen[0]["day"]["S"].startswith("investigate#")


# --- the signed-in chat ---------------------------------------------------------------------

def signed_in(tmp_path: Path) -> tuple[Any, Any, Any]:
    pytest.importorskip("langgraph")
    from langgraph.checkpoint.memory import InMemorySaver

    from agentic_reporting.api import web_api
    from agentic_reporting.api.cloud_api import CloudApp
    from agentic_reporting.core.identity import User
    from agentic_reporting.core.store.memory import MemoryStore
    app = CloudApp(DemoSetup(AW, "fake", "fake", MemoryBudget(100, 1.0)))
    web = web_api.Web(web_api.WebStores(MemoryStore(), InMemorySaver(), None), lambda p: None,
                      web_api.WebSettings(skills_root=tmp_path / "skills"))
    return web, app, User("51e3bd2a-0001-7000-a000-000000000001", frozenset(), "asha")


def test_the_signed_in_chat_needs_both_and_counts_per_user(tmp_path, monkeypatch) -> None:
    from agentic_reporting.core.identity import owner_of
    web, app, user = signed_in(tmp_path)
    code, out = web.ask(user, {"message": DEC, "investigate": True}, app)
    assert code == 200 and out["answer"]["route"] != "investigate"            # switch off
    monkeypatch.setenv("INVESTIGATE_ENABLED", "1")
    monkeypatch.setenv("INVESTIGATE_DAILY_MAX", "1")
    code, out = web.ask(user, {"message": DEC}, app)
    assert code == 200 and out["answer"]["route"] != "investigate"            # no flag
    code, out = web.ask(user, {"message": DEC, "investigate": True}, app)
    assert code == 200 and out["answer"]["route"] == "investigate"
    day = web.store.get(owner_of(user), "budget", _day(web))
    assert day and day["investigations"] == 1
    code, out = web.ask(user, {"message": JUNE, "investigate": True}, app)
    assert out["answer"]["status"] == "limited" and "most allowed" in out["answer"]["text"]


def test_the_signed_in_handler_strips_the_flag(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("INVESTIGATE_ENABLED", "1")
    from agentic_reporting.api import web_api
    seen: list[dict] = []

    class Spy:
        def ask(self, user: Any, body: dict, app: Any) -> tuple[int, dict]:
            seen.append(dict(body))
            return 200, {}

    class Ok:
        enabled = True
    claims = {"sub": "51e3bd2a-0001-7000-a000-000000000001", "token_use": "access",
              "username": "asha", "client_id": "c"}
    event = {"version": "2.0", "rawPath": "/api/me/ask", "routeKey": "POST /api/me/ask",
             "headers": {"content-type": "application/json"}, "isBase64Encoded": False,
             "requestContext": {"http": {"method": "POST", "path": "/api/me/ask"},
                                "authorizer": {"jwt": {"claims": claims}}},
             "body": json.dumps({"message": DEC, "investigate": True})}
    for var in ("ORIGIN_SECRET", "AUTH_ISSUER", "AUTH_CLIENT_ID"):
        monkeypatch.delenv(var, raising=False)
    web_api.handle(event, lambda: Ok(), Spy())  # type: ignore[arg-type]
    assert seen and "investigate" not in seen[0]


def _day(web: Any) -> str:
    from agentic_reporting.api.web_api import _now_iso
    return _now_iso(web.clock())[:10]
