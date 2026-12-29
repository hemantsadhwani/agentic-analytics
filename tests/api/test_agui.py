"""The AG-UI routes (ADR-0031), offline: real steps, then the checked answer as typed blocks.

What is proved here:

* ``/api/agui`` sends RUN_STARTED, balanced STEP_STARTED/STEP_FINISHED pairs, ONE
  STATE_SNAPSHOT that validates as ``AnswerState``, then RUN_FINISHED; never a text-message
  event (no words before the checker, ADR-0029);
* the steps are real: each stage is reported by the chat core as it starts and finishes,
  around the very call it names (the model writes the SQL inside ``write_sql``; the checker
  reads the words inside ``check``); with no callback the core reports nothing;
* the snapshot is the same answer ``/api/ask`` gives, and the keep-alive lines stay;
* a refusal by the core (paused, bad input) and a crash end in RUN_ERROR, with no snapshot;
* ``/api/me/agui`` checks the token exactly as ``/api/me/ask`` does (same codes, same body),
  keeps the thread rules of the web gate, and cannot read another user's thread;
* the old routes and ``/openapi.json`` are unchanged; without the AG-UI package the two new
  routes answer 503 and nothing else changes.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("ag_ui")
pytest.importorskip("jwt")
pytest.importorskip("langgraph")
pytest.importorskip("moto")

from fastapi.testclient import TestClient  # noqa: E402
from session_helpers import Q_CANADA  # noqa: E402
from test_service import ASHA_T, RAVI_T, client, me, token, verifier, web  # noqa: E402,F401
from test_web_api import ISSUER, aws, chat_app  # noqa: E402,F401

from agentic_reporting.agents.sales_chat.blocks import AnswerState  # noqa: E402
from agentic_reporting.api import service  # noqa: E402
from agentic_reporting.api.service import agui_run, create  # noqa: E402
from agentic_reporting.core import progress  # noqa: E402

STEP_EVENTS = {"STEP_STARTED", "STEP_FINISHED"}


def run_input(text: str | None = Q_CANADA, **props: Any) -> dict[str, Any]:
    messages = [{"id": "a0", "role": "assistant", "content": "Hello."}]
    if text is not None:
        messages.append({"id": "u1", "role": "user", "content": text})
    return {"threadId": "t-1", "runId": "r-1", "state": {}, "messages": messages, "tools": [],
            "context": [], "forwardedProps": props}


def stream(c: TestClient, path: str, body: Any, auth: str | None = None) -> tuple[int, list[Any], str]:
    """(status, the events in order, the raw text). Comment lines (keep-alives) are kept as
    the string ``":"``; data lines are parsed JSON."""
    headers = {"authorization": auth} if auth else {}
    with c.stream("POST", path, json=body, headers=headers) as r:
        raw = "".join(r.iter_text())
        code = r.status_code
    if code != 200:
        return code, [], raw
    events: list[Any] = []
    for chunk in raw.split("\n\n"):
        if chunk.startswith(":"):
            events.append(":")
        elif chunk.startswith("data: "):
            events.append(json.loads(chunk.removeprefix("data: ")))
    return code, events, raw


def types(events: list[Any]) -> list[str]:
    return [e["type"] for e in events if e != ":"]


def steps(events: list[Any]) -> list[tuple[str, str]]:
    return [(e["type"], e["stepName"]) for e in events if e != ":" and e["type"] in STEP_EVENTS]


def assert_balanced(events: list[Any]) -> None:
    open_: list[str] = []
    for kind, name in steps(events):
        if kind == "STEP_STARTED":
            open_.append(name)
        else:
            assert open_ and open_.pop() == name, steps(events)
    assert not open_


# --- the open route ----------------------------------------------------------------------------

def test_event_order_real_steps_one_snapshot_no_text(client):  # noqa: F811
    code, events, raw = stream(client, "/api/agui", run_input())
    assert code == 200
    t = types(events)
    assert t[0] == "RUN_STARTED" and t[-2:] == ["STATE_SNAPSHOT", "RUN_FINISHED"]
    assert set(t[1:-2]) == STEP_EVENTS and t.count("STATE_SNAPSHOT") == 1
    assert not any(x.startswith("TEXT_MESSAGE") for x in t) and "TEXT_MESSAGE" not in raw
    assert events[0]["threadId"] == "t-1" and events[0]["runId"] == "r-1"
    assert_balanced(events)
    names = [n for k, n in steps(events) if k == "STEP_STARTED"]
    assert names == ["understand", "resolve_dates", "write_sql", "run_sql", "write_answer"]
    snap = AnswerState.model_validate(events[-2]["snapshot"])
    plain = client.post("/api/ask", json={"question": Q_CANADA}).json()
    assert snap.status == plain["status"] == "answered" and snap.question == plain["question"]
    assert snap.blocks[0].type == "summary" and snap.blocks[0].text == plain["text"]
    # Which chart the rows get depends on the sample database present (tests/agents/sales_chat/test_blocks.py
    # proves each rule); here: the words first, the rows as a table, the working last.
    kinds = [b.type for b in snap.blocks]
    assert kinds[0] == "summary" and kinds[-1] == "working" and "table" in kinds
    assert snap.blocks[-1].queries == [plain["sql"]]


def test_content_parts_and_the_last_user_message_are_read(client):  # noqa: F811
    body = run_input("ignored")
    body["messages"].append({"id": "u2", "role": "user",
                             "content": [{"type": "text", "text": Q_CANADA}]})
    _, events, _ = stream(client, "/api/agui", body)
    assert AnswerState.model_validate(events[-2]["snapshot"]).question == Q_CANADA


def test_a_clarifying_reply_goes_through_forwarded_props(client):  # noqa: F811
    _, events, _ = stream(client, "/api/agui", run_input(metric="not_a_metric"))
    assert types(events)[-1] == "RUN_ERROR" and events[-1]["code"] == "bad_request"   # the core's rule


def test_keep_alive_lines_while_the_core_works(client, chat_app, monkeypatch):  # noqa: F811
    monkeypatch.setattr(agui_run, "KEEPALIVE_S", 0.02)
    real = chat_app.ask

    def slow(body: dict[str, Any]) -> Any:
        time.sleep(0.2)
        return real(body)

    chat_app.ask = slow
    _, events, _ = stream(client, "/api/agui", run_input())
    assert ":" in events and types(events)[-1] == "RUN_FINISHED"


def test_a_refusal_by_the_core_is_run_error_without_a_snapshot(client, chat_app):  # noqa: F811
    chat_app.enabled = False
    code, events, _ = stream(client, "/api/agui", run_input())
    assert code == 200 and types(events) == ["RUN_STARTED", "RUN_ERROR"]
    assert events[-1]["code"] == "paused" and "paused" in events[-1]["message"]


def test_a_crash_is_run_error_and_says_nothing_inside(client, chat_app):  # noqa: F811
    def boom(body: dict[str, Any]) -> Any:
        with progress.stage("understand"):
            raise RuntimeError("secret detail")

    chat_app.ask = boom
    _, events, raw = stream(client, "/api/agui", run_input())
    assert types(events) == ["RUN_STARTED", "STEP_STARTED", "STEP_FINISHED", "RUN_ERROR"]
    assert events[-1]["code"] == "internal" and "secret" not in raw


def test_bad_requests_get_the_one_error_shape(client):  # noqa: F811
    r = client.post("/api/agui", json=run_input(text=None))
    assert r.status_code == 400 and r.json()["error"] == "bad_request"
    r = client.post("/api/agui", json={"messages": []})                 # no threadId / runId
    assert r.status_code == 400 and r.json()["error"] == "bad_request"
    assert client.post("/api/agui", json=run_input("x" * 5000)).status_code == 413
    _, events, _ = stream(client, "/api/agui", run_input("   "))
    assert events[-1]["type"] == "RUN_ERROR" and events[-1]["code"] == "bad_request"


# --- the steps are real: reported by the core, around the work they name --------------------

def test_stages_wrap_the_calls_they_name():
    """The model call that writes the SQL happens INSIDE write_sql; the rows are read inside
    run_sql; the checker reads the words inside check. A golden question on AdventureWorks whose
    answer the model writes (several rows), so every stage of the SQL route runs."""
    from agentic_reporting.agents.sales_chat import chat
    from agentic_reporting.agents.sales_chat.chat import model_sentence
    aw = Path(__file__).resolve().parents[2] / "samples" / "adventureworks.sqlite"
    if not aw.is_file():
        pytest.skip("samples/adventureworks.sqlite not built (python samples/load_adventureworks.py)")
    sql_p, ans_p = chat.get_providers("fake", aw)
    log: list[str] = []

    class Spy:
        def __init__(self, inner: Any, tag: str) -> None:
            self.inner, self.tag = inner, tag
            self.name, self.model = inner.name, inner.model

        def complete(self, **kw: Any) -> Any:
            log.append(f"model:{self.tag}")
            return self.inner.complete(**kw)

    real_check = model_sentence.check_section

    def check_spy(*a: Any, **k: Any) -> Any:
        log.append("checker")
        return real_check(*a, **k)

    model_sentence.check_section, saved = check_spy, model_sentence.check_section
    try:
        with progress.reporting(lambda e, n: log.append(f"{e}:{n}")):
            a = chat.ask("Internet sales by sales territory group in Q3 2013", aw,
                         Spy(sql_p, "sql"), Spy(ans_p, "answer"))
    finally:
        model_sentence.check_section = saved
    assert a.status == "answered" and a.answer_mode == "model"
    i = log.index("started:write_sql")
    assert log[i:i + 3] == ["started:write_sql", "model:sql", "finished:write_sql"]
    j = log.index("started:write_answer")
    assert log[j:j + 3] == ["started:write_answer", "model:answer", "finished:write_answer"]
    k = log.index("started:check")
    assert log[k:k + 3] == ["started:check", "checker", "finished:check"]
    assert log.index("finished:run_sql") < j < k


def test_no_callback_means_the_core_reports_nothing():
    with progress.stage("anything"):
        pass                                       # no callback set: a no-op, no error
    seen: list[tuple[str, str]] = []
    with progress.reporting(lambda e, n: seen.append((e, n))), progress.stage("a"):
        pass
    with progress.stage("b"):
        pass
    assert seen == [("started", "a"), ("finished", "a")]


def test_a_failing_callback_never_breaks_the_answer():
    def bad(e: str, n: str) -> None:
        raise ValueError("listener down")

    with progress.reporting(bad), progress.stage("x"):
        result = 42
    assert result == 42


# --- the signed-in route ---------------------------------------------------------------------

@pytest.mark.parametrize("auth", [
    None,
    "Bearer " + token(token_use="id"),
    "Bearer " + token(client_id="another-app"),
    "Bearer " + token(iss=ISSUER + "X"),
    "Bearer " + token(exp=int(time.time()) - 3600, iat=int(time.time()) - 7200),
    "Bearer not.a.token",
])
def test_me_agui_checks_the_token_exactly_as_me_ask(client, auth):  # noqa: F811
    old = me(client, "POST", "/api/me/ask", auth=auth, json={"message": Q_CANADA})
    new = me(client, "POST", "/api/me/agui", auth=auth, json=run_input())
    assert old.status_code == new.status_code == 401
    assert old.json() == new.json() and new.json()["error"] == "not_signed_in"


def test_me_agui_turns_keep_the_thread_rules(client):  # noqa: F811
    code, events, _ = stream(client, "/api/me/agui", run_input(), auth=ASHA_T)
    assert code == 200 and types(events)[-1] == "RUN_FINISHED"
    assert_balanced(events)
    first = AnswerState.model_validate(events[-2]["snapshot"])
    assert first.status == "answered" and first.thread
    names = [n for k, n in steps(events) if k == "STEP_STARTED"]
    assert names[0] == "rewrite" and "write_sql" in names           # the signed-in path's stages
    # the turn is saved, as a /api/me/ask turn is
    mine = me(client, "GET", f"/api/me/threads/{first.thread}")
    assert mine.status_code == 200 and mine.json()["turns"][0]["message"] == Q_CANADA
    # continue the same thread
    _, events, _ = stream(client, "/api/me/agui", run_input(Q_CANADA, thread=first.thread), auth=ASHA_T)
    again = AnswerState.model_validate(events[-2]["snapshot"])
    assert again.thread == first.thread
    assert len(me(client, "GET", f"/api/me/threads/{first.thread}").json()["turns"]) == 2
    # another user cannot continue it: the web gate's own refusal, as on /api/me/ask
    _, events, _ = stream(client, "/api/me/agui", run_input(Q_CANADA, thread=first.thread), auth=RAVI_T)
    theirs = AnswerState.model_validate(events[-2]["snapshot"])
    old = me(client, "POST", "/api/me/ask", auth=RAVI_T,
             json={"message": Q_CANADA, "thread": first.thread}).json()
    assert theirs.status == old["answer"]["status"] == "refused"
    assert [b.type for b in theirs.blocks] == ["notice"] and theirs.blocks[0].text == old["answer"]["text"]
    assert theirs.thread is None and old["thread"] is None


def test_me_agui_bad_thread_is_the_gates_400(client):  # noqa: F811
    _, events, _ = stream(client, "/api/me/agui", run_input(thread="x" * 100), auth=ASHA_T)
    assert types(events) == ["RUN_STARTED", "RUN_ERROR"] and events[-1]["code"] == "bad_request"


# --- nothing old changed ------------------------------------------------------------------------

def test_old_routes_and_the_contract_are_unchanged(client):  # noqa: F811
    plain = client.post("/api/ask", json={"question": Q_CANADA})
    assert plain.status_code == 200 and plain.json()["status"] == "answered"
    spec = client.get("/openapi.json").json()
    for p in ("/api/ask", "/api/ask/stream", "/api/agui", "/api/me/ask", "/api/me/agui",
              "/api/me/threads", "/api/me/threads/{thread}", "/api/me/memory", "/api/reports",
              "/api/reports/run", "/api/reports/{thread}", "/api/reports/{thread}/decision"):
        assert p in spec["paths"], p
    assert "RunAgentInput" in spec["components"]["schemas"]


def test_without_the_package_the_routes_answer_503(chat_app, web, verifier, monkeypatch):  # noqa: F811
    monkeypatch.setattr(create, "RunAgentInput", None)
    with TestClient(service.create_app(lambda: chat_app, lambda: web, verifier=verifier)) as c:
        r = c.post("/api/agui", json=run_input())
        assert r.status_code == 503 and r.json()["error"] == "not_set_up"
        assert me(c, "POST", "/api/me/agui", auth=None, json=run_input()).status_code == 401
        assert me(c, "POST", "/api/me/agui", json=run_input()).status_code == 503
        assert c.post("/api/ask", json={"question": Q_CANADA}).status_code == 200
        assert "/api/agui" in c.get("/openapi.json").json()["paths"]
