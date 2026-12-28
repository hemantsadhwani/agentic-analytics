"""The demand agent as one container on AgentCore (ADR-0051): the ping, the card, and the hand-off."""

from __future__ import annotations

import threading

import pytest

pytest.importorskip("a2a")
pytest.importorskip("jwt")

from demand_helpers import Kit, message, request_part, rpc, send  # noqa: E402

from demand_agent import agentcore  # noqa: E402
from demand_agent.app import build_app  # noqa: E402
from demand_agent.config import REQUIRED, Settings  # noqa: E402

ADDRESS = "https://bedrock-agentcore.ap-south-1.amazonaws.com/runtimes/arn%3Aaws%3Ax/invocations"
CARD = "/.well-known/agent-card.json"


@pytest.fixture
def kit() -> Kit:
    return Kit()


def app_of(kit: Kit, running: agentcore.Running | None = None, address: str = ADDRESS, dispatch=None):
    deps = kit.deps(dispatch)
    deps.bindings = agentcore.BINDINGS
    return agentcore.on_agentcore(build_app(deps), running or agentcore.Running(), address)


def open_review(app, kit: Kit, **headers):
    return send(app, "POST", "/", headers=kit.headers(**headers),
                json=rpc("SendMessage", {"message": message(request_part()),
                                         "configuration": {"returnImmediately": True}}))


def test_the_card_names_the_public_address_and_only_the_binding_that_is_passed_on(kit) -> None:
    card = send(app_of(kit), "GET", CARD).json()
    assert [(i["url"], i["protocolBinding"]) for i in card["supportedInterfaces"]] == [(ADDRESS, "JSONRPC")]


def test_without_a_public_address_the_card_uses_the_host(kit) -> None:
    card = send(app_of(kit, address=""), "GET", CARD).json()
    assert card["supportedInterfaces"][0]["url"] == "http://agent.test"


def test_ping_needs_no_token_and_says_nothing_about_a_review(kit) -> None:
    running = agentcore.Running()
    app = app_of(kit, running)
    assert send(app, "GET", "/ping").json() == {"status": "Healthy"}
    with running:
        assert send(app, "GET", "/ping").json() == {"status": "HealthyBusy"}
    assert send(app, "GET", "/ping").json() == {"status": "Healthy"}


def test_the_door_still_asks_for_both_tokens(kit) -> None:
    app = app_of(kit)
    assert open_review(app, kit, agent=None).status_code == 401
    assert open_review(app, kit, user=None).json()["error"] == "no_user"
    assert open_review(app, kit).json()["result"]["task"]["status"]["state"] == "TASK_STATE_SUBMITTED"


def test_the_machine_is_busy_from_the_answer_until_the_review_ends(kit) -> None:
    running, may_end, seen = agentcore.Running(), threading.Event(), []

    def review(event) -> None:
        seen.append(event)
        may_end.wait(10)
    app = app_of(kit, running, dispatch=agentcore.thread_dispatch(review, running))
    task = open_review(app, kit).json()["result"]["task"]
    assert running.status == "HealthyBusy"
    may_end.set()
    _join()
    assert running.status == "Healthy"
    assert [event["task_id"] for event in seen] == [task["id"]]


def test_a_review_that_crashes_does_not_keep_the_machine_busy(kit) -> None:
    running = agentcore.Running()

    def broken(event) -> None:
        raise ValueError("boom")
    agentcore.thread_dispatch(broken, running)("task-1", "trace-1")
    _join()
    assert running.status == "Healthy"


def _join() -> None:
    for thread in threading.enumerate():
        if thread.name.startswith("review-"):
            thread.join(10)


def test_it_needs_no_worker_function_but_every_sign_in_setting(monkeypatch) -> None:
    for name in REQUIRED:
        monkeypatch.setenv(name, "https://x")
    monkeypatch.delenv("DEMAND_WORKER_FUNCTION")
    assert Settings.from_env(own_worker=True).worker_function == ""
    with pytest.raises(RuntimeError, match="DEMAND_WORKER_FUNCTION"):
        Settings.from_env()
    monkeypatch.delenv("AUTH_CLIENT_ID")
    with pytest.raises(RuntimeError, match="AUTH_CLIENT_ID"):
        Settings.from_env(own_worker=True)
