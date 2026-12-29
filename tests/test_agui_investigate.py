"""The AG-UI stream for investigations (ADR-0035), offline.

A fake chat app plays a scripted investigation through ``progress`` exactly as the contract
says (``progress.update("investigation", dump)``, ``progress.task(...)`` around each task, stages
inside tasks on the task's own thread). What is proved here:

* opted in (``forwardedProps.progress = "1"``): each task is a sub-agent (started, then finished
  or error), the steps inside a task carry its ``subagentRunId``, each state update is a
  ``working`` snapshot of the plan and the findings so far, then the final checked snapshot, then
  ``RUN_FINISHED``; never a text-message event, never a summary before the end;
* not opted in (an old cached page, any other client): exactly today's stream: untagged step
  pairs, one final snapshot, no sub-agent event;
* events from many threads at once: none is lost, and every step and sub-agent that started is
  closed, also when a task passed its time limit with a step still open;
* a snapshot that fails to build is skipped and logged; the run still ends with its answer;
* only the two AG-UI routes ask for an investigation (``"investigate": True``); no body sent to
  ``/api/ask``, ``/api/ask/stream`` or ``/api/me/ask`` can set it.
"""

from __future__ import annotations

import contextvars
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("ag_ui")
pytest.importorskip("jwt")
pytest.importorskip("langgraph")
pytest.importorskip("moto")

from fastapi.testclient import TestClient  # noqa: E402
from investigation_fixture import (  # noqa: E402
    Q_DEC,
    answer_body,
    by_channel,
    documents,
    forecast,
    wire,
)
from test_agui import run_input, stream, types  # noqa: E402
from test_service import ASHA_T, verifier, web  # noqa: E402,F401
from test_web_api import aws  # noqa: E402,F401

from agentic_reporting.agents.sales_chat.blocks import AnswerState  # noqa: E402
from agentic_reporting.api import service  # noqa: E402
from agentic_reporting.core import progress  # noqa: E402

SUB = {"SUBAGENT_STARTED", "SUBAGENT_FINISHED", "SUBAGENT_ERROR"}


# --- a fake app that plays one investigation through the progress contract -------------------

def in_parallel(jobs: list[Any]) -> None:
    """Run ``jobs`` on worker threads with this thread's context, as LangGraph does."""
    with ThreadPoolExecutor(max_workers=max(1, len(jobs))) as pool:
        for f in [pool.submit(contextvars.copy_context().run, j) for j in jobs]:
            f.result()


class Scripted:
    """``ask`` plays: understand, plan (snapshot), three tasks in parallel (t3 fails), a follow-up
    round (t4), write and check, then the answer body. Records every body it was given."""

    enabled = True

    def __init__(self, fail: str | None = "t3", bad_snapshot: bool = False) -> None:
        self.bodies: list[dict[str, Any]] = []
        self.fail, self.bad_snapshot = fail, bad_snapshot

    def health(self) -> tuple[int, dict[str, Any]]:
        return 200, {"ok": True}

    def _publish(self, states: dict[str, str], found: list[Any], status: str = "running") -> None:
        if progress.wants_updates():
            progress.update("investigation", wire(status=status, states=states, findings=found).model_dump())

    def ask(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        self.bodies.append(dict(body))
        with progress.stage("understand"):
            pass
        with progress.stage("plan"):
            pass
        states = {"t1": "queued", "t2": "queued", "t3": "queued"}
        found: list[Any] = []
        if self.bad_snapshot:
            progress.update("investigation", {"id": "x", "status": "nonsense"})
        self._publish(states, found)
        lock = threading.Lock()
        gate = threading.Barrier(3, timeout=5)

        def job(tid: str, agent: str, label: str, steps: list[str], finding: Any) -> Any:
            def run() -> None:
                try:
                    with progress.task(tid, agent, label):
                        with lock:
                            states[tid] = "running"
                        self._publish(dict(states), list(found))
                        gate.wait()                  # all three tasks are running at once
                        for s in steps:
                            with progress.stage(s):
                                time.sleep(0.005)
                        if tid == self.fail:
                            raise RuntimeError("tool down")
                        with lock:
                            states[tid] = "done"
                            found.append(finding)
                except RuntimeError:
                    with lock:
                        states[tid] = "failed"
                self._publish(dict(states), list(found))
            return run

        in_parallel([job("t1", "sales", "Sales analyst", ["pick_cuts", "run_cut", "run_cut"], by_channel()),
                     job("t2", "forecast", "Forecast check", ["call_tool"], forecast()),
                     job("t3", "documents", "Documents", ["retrieve"], documents())])
        with progress.stage("follow_up"):
            pass
        states["t4"] = "queued"                      # round 2: one follow-up task
        with progress.task("t4", "sales", "Sales analyst"), progress.stage("run_cut"):
            pass
        states["t4"] = "done"
        self._publish(dict(states), list(found), status="writing")
        with progress.stage("write_answer"):
            pass
        with progress.stage("check"):
            pass
        return 200, answer_body(wire(states=states, findings=list(found)))


class FakeWeb:
    """The signed-in gate, reduced to what the AG-UI route calls: ``ask(user, turn, app)``."""

    def __init__(self) -> None:
        self.turns: list[dict[str, Any]] = []

    def ask(self, user: Any, turn: dict[str, Any], app: Any) -> tuple[int, dict[str, Any]]:
        self.turns.append(dict(turn))
        with progress.stage("rewrite"):
            pass
        code, body = app.ask({"question": turn["message"], **{k: v for k, v in turn.items()
                                                               if k == "investigate"}})
        return code, {"thread": "th-1", "turn": 1, "answer": body}


@pytest.fixture
def scripted() -> Scripted:
    return Scripted()


@pytest.fixture
def fake_web() -> FakeWeb:
    return FakeWeb()


@pytest.fixture
def api(scripted, fake_web, verifier, monkeypatch):  # noqa: F811
    monkeypatch.delenv("ORIGIN_SECRET", raising=False)
    with TestClient(service.create_app(get_app=lambda: scripted, get_web=lambda: fake_web,
                                       verifier=verifier)) as c:
        yield c


def real(events: list[Any]) -> list[dict[str, Any]]:
    return [e for e in events if e != ":"]


def assert_all_closed(events: list[Any]) -> None:
    """Every step closes (matched by name and sub-agent), inside its sub-agent's lifetime;
    every sub-agent ends exactly once."""
    open_steps: dict[tuple[str | None, str], int] = {}
    alive: set[str] = set()
    ended: set[str] = set()
    for e in real(events):
        t, sub = e["type"], e.get("subagentRunId")
        if t == "SUBAGENT_STARTED":
            assert sub not in alive and sub not in ended
            alive.add(sub)
        elif t in ("SUBAGENT_FINISHED", "SUBAGENT_ERROR"):
            assert sub in alive, e
            assert not [k for k, n in open_steps.items() if k[0] == sub and n], "steps open at end"
            alive.discard(sub)
            ended.add(sub)
        elif t == "STEP_STARTED":
            if sub is not None:
                assert sub in alive, e
            open_steps[(sub, e["stepName"])] = open_steps.get((sub, e["stepName"]), 0) + 1
        elif t == "STEP_FINISHED":
            k = (sub, e["stepName"])
            assert open_steps.get(k), e
            open_steps[k] -= 1
    assert not alive and not any(open_steps.values())


# --- opted in --------------------------------------------------------------------------------

def test_live_progress_sub_agents_working_snapshots_then_the_answer(api, scripted):
    code, events, raw = stream(api, "/api/agui", run_input(Q_DEC, progress="1"))
    assert code == 200
    t = types(events)
    assert t[0] == "RUN_STARTED" and t[-2:] == ["STATE_SNAPSHOT", "RUN_FINISHED"]
    assert "TEXT_MESSAGE" not in raw
    assert scripted.bodies == [{"question": Q_DEC, "investigate": True}]
    # four tasks, each a sub-agent; t3 failed
    starts = [e for e in real(events) if e["type"] == "SUBAGENT_STARTED"]
    assert [s["subagentRunId"] for s in starts if s["subagentRunId"].endswith("t4")] == ["r-1:t4"]
    assert sorted(s["subagentRunId"] for s in starts) == ["r-1:t1", "r-1:t2", "r-1:t3", "r-1:t4"]
    assert {s["name"] for s in starts} == {"sales", "forecast", "documents"}
    assert {s["description"] for s in starts} == {"Sales analyst", "Forecast check", "Documents"}
    errors = [e for e in real(events) if e["type"] == "SUBAGENT_ERROR"]
    assert [e["subagentRunId"] for e in errors] == ["r-1:t3"] and errors[0]["code"] == "task_failed"
    assert t.count("SUBAGENT_FINISHED") == 3
    # the three round-1 tasks ran at the same time: all started before any ended
    first_end = min(i for i, x in enumerate(t) if x in ("SUBAGENT_FINISHED", "SUBAGENT_ERROR"))
    assert t[:first_end].count("SUBAGENT_STARTED") == 3
    # steps inside a task carry its run id; steps outside carry none
    tagged = {(e["stepName"], e.get("subagentRunId")) for e in real(events) if e["type"] == "STEP_STARTED"}
    assert ("understand", None) in tagged and ("check", None) in tagged
    assert ("pick_cuts", "r-1:t1") in tagged and ("retrieve", "r-1:t3") in tagged
    assert ("call_tool", "r-1:t2") in tagged and ("run_cut", "r-1:t4") in tagged
    assert_all_closed(events)
    # working snapshots: plan and findings only, status working; the last one is the answer
    snaps = [AnswerState.model_validate(e["snapshot"]) for e in real(events) if e["type"] == "STATE_SNAPSHOT"]
    assert len(snaps) >= 5
    for s in snaps[:-1]:
        assert s.status == "working" and s.blocks[0].type == "plan"
        assert {b.type for b in s.blocks} <= {"plan", "finding"}
    assert [len(s.blocks) for s in snaps[:-1]][0] == 1                    # the plan, nothing found yet
    assert max(len(s.blocks) for s in snaps[:-1]) == 3                    # two findings arrived
    final = snaps[-1]
    assert final.status == "answered"
    assert [b.type for b in final.blocks][:3] == ["summary", "data_notes", "plan"]
    assert final.blocks[-1].type == "working" and final.blocks[-1].route == "investigate"  # type: ignore[union-attr]


def test_me_agui_opted_in_carries_the_flag_and_the_progress(api, fake_web, scripted):
    code, events, _ = stream(api, "/api/me/agui", run_input(Q_DEC, progress="1"), auth=ASHA_T)
    assert code == 200 and types(events)[-1] == "RUN_FINISHED"
    assert fake_web.turns == [{"message": Q_DEC, "investigate": True}]
    assert types(events).count("SUBAGENT_STARTED") == 4
    snaps = [e["snapshot"] for e in real(events) if e["type"] == "STATE_SNAPSHOT"]
    assert all(s["thread"] is None for s in snaps[:-1]) and snaps[-1]["thread"] == "th-1"
    assert_all_closed(events)


# --- not opted in: today's stream ---------------------------------------------------------------

@pytest.mark.parametrize("props", [{}, {"progress": "0"}, {"metric": "total_sales"}])
def test_not_opted_in_is_todays_stream(api, scripted, props):
    code, events, _ = stream(api, "/api/agui", run_input(Q_DEC, **props))
    assert code == 200
    t = types(events)
    assert t[0] == "RUN_STARTED" and t[-2:] == ["STATE_SNAPSHOT", "RUN_FINISHED"]
    assert set(t[1:-2]) == {"STEP_STARTED", "STEP_FINISHED"} and t.count("STATE_SNAPSHOT") == 1
    assert not any("subagentRunId" in e for e in real(events))
    assert_all_closed(events)
    assert AnswerState.model_validate(events[-2]["snapshot"]).status == "answered"
    assert scripted.bodies[-1]["investigate"] is True              # the route still asks for one


# --- many threads at once ---------------------------------------------------------------------

class Swarm:
    """``n`` tasks at once, each ``k`` stages, all started before any ends (a barrier)."""

    enabled = True

    def __init__(self, n: int = 8, k: int = 6) -> None:
        self.n, self.k = n, k

    def ask(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        gate = threading.Barrier(self.n, timeout=5)

        def job(i: int) -> Any:
            def run() -> None:
                with progress.task(f"t{i}", "sales", "Sales analyst"):
                    gate.wait()
                    for j in range(self.k):
                        with progress.stage(f"s{j}"):
                            pass
                    progress.update("investigation", wire(status="running").model_dump())
            return run

        with progress.stage("plan"):
            pass
        in_parallel([job(i) for i in range(self.n)])
        return 200, answer_body()


@pytest.mark.parametrize("live", ["1", None])
def test_no_event_is_lost_across_threads(verifier, live, monkeypatch):  # noqa: F811
    monkeypatch.delenv("ORIGIN_SECRET", raising=False)
    swarm = Swarm()
    with TestClient(service.create_app(get_app=lambda: swarm, get_web=lambda: None,
                                       verifier=verifier)) as c:
        for _ in range(5):
            props = {"progress": live} if live else {}
            _, events, _ = stream(c, "/api/agui", run_input(Q_DEC, **props))
            t = types(events)
            assert t.count("STEP_STARTED") == t.count("STEP_FINISHED") == 1 + swarm.n * swarm.k
            if live:
                assert t.count("SUBAGENT_STARTED") == t.count("SUBAGENT_FINISHED") == swarm.n
                assert t.count("STATE_SNAPSHOT") == swarm.n + 1
            else:
                assert not (set(t) & SUB) and t.count("STATE_SNAPSHOT") == 1
            assert t[-1] == "RUN_FINISHED"
            assert_all_closed(events)


class Late:
    """One task passes its time limit while a step is still open (``limits.bounded`` drops its
    later events, so the step's ``finished`` never comes)."""

    enabled = True

    def ask(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        from agentic_reporting.agents.investigation.limits import bounded
        release = threading.Event()

        def slow() -> None:
            with progress.stage("run_cut"):
                release.wait(2)

        with progress.task("t1", "sales", "Sales analyst"):
            _, _, late = bounded(slow, 0.05)
            assert late
        release.set()
        time.sleep(0.05)                           # the late thread's "finished" is dropped
        return 200, answer_body()


@pytest.mark.parametrize("live", ["1", None])
def test_a_late_tasks_open_step_is_closed(verifier, live, monkeypatch):  # noqa: F811
    monkeypatch.delenv("ORIGIN_SECRET", raising=False)
    with TestClient(service.create_app(get_app=Late, get_web=lambda: None, verifier=verifier)) as c:
        props = {"progress": live} if live else {}
        _, events, _ = stream(c, "/api/agui", run_input(Q_DEC, **props))
    t = types(events)
    assert t.count("STEP_STARTED") == t.count("STEP_FINISHED") == 1
    assert_all_closed(events)
    if live:
        i = t.index("STEP_FINISHED")
        assert t[i + 1] == "SUBAGENT_FINISHED"            # closed before its sub-agent ended
        assert real(events)[i]["subagentRunId"] == "r-1:t1"


def test_a_snapshot_that_fails_is_skipped_and_logged(verifier, monkeypatch, capsys):  # noqa: F811
    monkeypatch.delenv("ORIGIN_SECRET", raising=False)
    app = Scripted(bad_snapshot=True)
    with TestClient(service.create_app(get_app=lambda: app, get_web=lambda: None,
                                       verifier=verifier)) as c:
        _, events, _ = stream(c, "/api/agui", run_input(Q_DEC, progress="1"))
    t = types(events)
    assert t[-2:] == ["STATE_SNAPSHOT", "RUN_FINISHED"]
    snaps = [e["snapshot"] for e in real(events) if e["type"] == "STATE_SNAPSHOT"]
    assert all(s["blocks"] for s in snaps)
    assert "agui_snapshot_skipped" in capsys.readouterr().out


# --- the flag: only the AG-UI routes set it -----------------------------------------------------

def test_no_public_body_can_ask_for_an_investigation(api, scripted, fake_web):
    forged = {"question": Q_DEC, "investigate": True}
    assert api.post("/api/ask", json=forged).status_code == 200
    with api.stream("POST", "/api/ask/stream", json=forged) as r:
        "".join(r.iter_text())
    assert [("investigate" in b) for b in scripted.bodies] == [False, False]
    r = api.post("/api/me/ask", json={"message": Q_DEC, "investigate": True},
                 headers={"authorization": ASHA_T})
    assert r.status_code == 200 and fake_web.turns == [{"message": Q_DEC}]


def test_forwarded_props_cannot_switch_anything_else_on(api, scripted):
    stream(api, "/api/agui", run_input(Q_DEC, investigate=False, question="other"))
    assert scripted.bodies == [{"question": Q_DEC, "investigate": True}]


def test_the_lambda_handler_strips_the_flag():
    from agentic_reporting.api import demo_api
    seen: list[dict[str, Any]] = []

    class App:
        def ask(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            seen.append(body)
            return 200, {"ok": True}

    import json
    event = {"rawPath": "/api/ask", "requestContext": {"http": {"method": "POST"}}, "headers": {},
             "body": json.dumps({"question": Q_DEC, "investigate": True})}
    demo_api.route(event, App)
    assert seen == [{"question": Q_DEC}]


# --- the translator on its own -------------------------------------------------------------------

def test_stream_progress_unit_rules():
    sp = service.StreamProgress("r", live=True,
                                snapshot=lambda d: AnswerState(status="working", question="q", blocks=[]))
    ev = sp.feed(("update", "task_started", {"task_id": "t1", "agent": "sales", "label": "Sales analyst"}))
    assert [e.type.value for e in ev] == ["SUBAGENT_STARTED"] and ev[0].subagent_run_id == "r:t1"
    assert sp.feed(("stage", "started", "run_cut", "t1"))[0].subagent_run_id == "r:t1"
    # started again while open (a retry): the old one ends as an error first, a new run id after
    ev = sp.feed(("update", "task_started", {"task_id": "t1", "agent": "sales", "label": "Sales analyst"}))
    assert [e.type.value for e in ev] == ["STEP_FINISHED", "SUBAGENT_ERROR", "SUBAGENT_STARTED"]
    assert ev[-1].subagent_run_id == "r:t1:2"
    done = sp.feed(("update", "task_finished", {"task_id": "t1", "ok": True}))
    assert done[0].type.value == "SUBAGENT_FINISHED"
    assert sp.feed(("stage", "started", "run_cut", "t1")) == []       # late: its task has ended
    assert sp.feed(("stage", "finished", "nothing_open", None)) == []
    assert sp.feed(("update", "task_finished", {"task_id": "t9", "ok": True})) == []
    sp.feed(("update", "task_started", {"task_id": "t2", "agent": "documents", "label": "Documents"}))
    sp.feed(("stage", "started", "retrieve", "t2"))
    sp.feed(("stage", "started", "write_answer", None))
    assert [e.type.value for e in sp.close()] == ["STEP_FINISHED", "SUBAGENT_ERROR", "STEP_FINISHED"]
    assert sp.close() == []
    off = service.StreamProgress("r", live=False)
    assert off.feed(("update", "task_started", {"task_id": "t1", "agent": "sales", "label": "x"})) == []
    assert off.feed(("stage", "started", "run_cut", "t1"))[0].subagent_run_id is None


# --- the real investigation, offline, through the stream ----------------------------------------

def test_the_real_investigation_streams_end_to_end(tmp_path, verifier, monkeypatch):  # noqa: F811
    """The backend's own graph on AdventureWorks with the fake model (the standard plan, code
    lines), through ``/api/agui`` opted in: the contract the two sides share, run for real."""
    from investigate_helpers import AW

    from agentic_reporting.agents.sales_chat import chat
    from agentic_reporting.api.demo_api import Demo, DemoSetup, MemoryBudget
    if not AW.exists():
        pytest.skip("needs samples/adventureworks.sqlite")
    monkeypatch.setattr(chat, "documents_for", lambda *a, **k: None)
    for var in ("INVESTIGATE_DAILY_MAX", "BUDGET_TABLE", "STATE_TABLE", "STATE_STORE",
                "PLANNER_MODEL", "ORIGIN_SECRET"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("INVESTIGATE_ENABLED", "1")
    demo = Demo(DemoSetup(AW, "fake", "fake", MemoryBudget(100, 1.0)))
    with TestClient(service.create_app(get_app=lambda: demo, get_web=lambda: None,
                                       verifier=verifier)) as c:
        _, live, _ = stream(c, "/api/agui", run_input(Q_DEC, progress="1"))
        _, old, _ = stream(c, "/api/agui", run_input(Q_DEC))
    t = types(live)
    assert t[0] == "RUN_STARTED" and t[-2:] == ["STATE_SNAPSHOT", "RUN_FINISHED"], t
    assert t.count("SUBAGENT_STARTED") >= 2
    assert t.count("SUBAGENT_STARTED") == t.count("SUBAGENT_FINISHED") + t.count("SUBAGENT_ERROR")
    assert any(e.get("subagentRunId") for e in real(live) if e["type"] == "STEP_STARTED")
    assert_all_closed(live)
    snaps = [AnswerState.model_validate(e["snapshot"]) for e in real(live) if e["type"] == "STATE_SNAPSHOT"]
    assert any(s.status == "working" and s.blocks and s.blocks[0].type == "plan" for s in snaps[:-1])
    assert all(s.status == "working" for s in snaps[:-1])
    final = snaps[-1]
    assert final.status == "answered"
    kinds = [b.type for b in final.blocks]
    assert kinds[0] == "summary" and "plan" in kinds and kinds.count("finding") >= 2, kinds
    assert kinds.index("data_notes") < kinds.index("plan") < kinds.index("finding")
    assert final.blocks[-1].route == "investigate"  # type: ignore[union-attr]
    # the same question without the opt-in: today's stream, same final answer kinds
    to = types(old)
    assert not (set(to) & SUB) and to.count("STATE_SNAPSHOT") == 1
    assert [b["type"] for b in old[-2]["snapshot"]["blocks"]] == kinds
    assert_all_closed(old)
