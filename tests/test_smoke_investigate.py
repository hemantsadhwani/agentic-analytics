"""The smoke test's investigation check (``infra/smoke.py --site``, ADR-0035), offline.

* Over real HTTP (uvicorn on this machine), the real investigation on AdventureWorks with the
  fake model passes the check: sub-agents, a working snapshot with the plan, a final answered
  snapshot with a plan and at least two findings.
* Switched off (``INVESTIGATE_ENABLED`` unset): the same check says "off", never "FAIL", when the
  health body does not say; when health says off, nothing is asked at all.
* When health says on, an answer that is not an investigation is a failure with a clear message.
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("ag_ui")
uvicorn = pytest.importorskip("uvicorn")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "infra"))
import smoke  # noqa: E402
from investigate_helpers import AW  # noqa: E402

from agentic_reporting.agents.sales_chat import chat  # noqa: E402
from agentic_reporting.api import service  # noqa: E402
from agentic_reporting.api.demo_api import Demo, DemoSetup, MemoryBudget  # noqa: E402


def _free_port() -> int:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def serve_and_read(app: Any) -> tuple[int, str, list[dict]]:
    api = service.create_app(get_app=lambda: app, get_web=lambda: None, verifier=None)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(api, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    events: list[dict] = []
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        status, ctype, _, _ = smoke.read_agui(f"http://127.0.0.1:{port}", smoke.INVESTIGATE_Q, 60,
                                              props={"progress": "1"}, events=events)
    finally:
        server.should_exit = True
        t.join(5)
    return status, ctype, events


@pytest.fixture
def demo(tmp_path, monkeypatch) -> Demo:
    if not AW.exists():
        pytest.skip("needs samples/adventureworks.sqlite")
    monkeypatch.setattr(chat, "documents_for", lambda *a, **k: None)
    for var in ("ORIGIN_SECRET", "INVESTIGATE_ENABLED", "INVESTIGATE_DAILY_MAX", "BUDGET_TABLE",
                "STATE_TABLE", "STATE_STORE", "PLANNER_MODEL"):
        monkeypatch.delenv(var, raising=False)
    return Demo(DemoSetup(AW, "fake", "fake", MemoryBudget(100, 1.0)))


def test_the_real_investigation_passes_the_smoke_check(demo, monkeypatch):
    monkeypatch.setenv("INVESTIGATE_ENABLED", "1")
    status, ctype, events = serve_and_read(demo)
    verdict, probs = smoke.investigation_problems(status, ctype, events, None)
    assert (verdict, probs) == ("ok", []), probs
    verdict, probs = smoke.investigation_problems(status, ctype, events, True)
    assert (verdict, probs) == ("ok", []), probs


def test_switched_off_is_off_not_a_failure(demo):
    status, ctype, events = serve_and_read(demo)          # INVESTIGATE_ENABLED unset
    verdict, probs = smoke.investigation_problems(status, ctype, events, None)
    assert verdict == "off" and "look switched off" in probs[0]
    # health says on, yet no investigation came back: that IS a failure, said plainly
    verdict, probs = smoke.investigation_problems(status, ctype, events, True)
    assert verdict == "FAIL"
    assert probs[0].startswith("/api/health says investigations are on, but the answer came by "
                               "route None (status 'not_understood')"), probs[0]
    assert any("no SUBAGENT_STARTED" in p for p in probs)
    assert any("no plan block" in p for p in probs) and any("findings" in p for p in probs)


def test_health_off_asks_nothing(monkeypatch, capsys):
    def boom(*a: Any, **k: Any) -> Any:
        raise AssertionError("no request when health says investigations are off")
    monkeypatch.setattr(smoke, "read_agui", boom)
    assert smoke.investigation_main("https://example.invalid", None, False) is False
    assert "[off] investigation" in capsys.readouterr().out


def test_health_reports_the_switch_and_the_planner_model(demo, monkeypatch):
    from agentic_reporting.agents.investigation import investigator
    _, h = demo.health()
    assert h["investigate"] == {"enabled": False, "planner_model": demo.sql_p.model,
                                "caps": investigator.health_caps()}
    assert set(h["investigate"]["caps"]) == {"tasks_per_round", "rounds", "model_calls", "usd",
                                             "hard_stop_seconds"}
    assert smoke.investigate_switch(h) is False
    monkeypatch.setenv("INVESTIGATE_ENABLED", "1")
    _, h = demo.health()
    assert h["investigate"]["enabled"] is True and smoke.investigate_switch(h) is True


def test_the_planner_model_on_bedrock_is_the_planner_setting(monkeypatch):
    from agentic_reporting.agents.investigation import investigator

    class App:
        sql_p = type("P", (), {"name": "bedrock-converse", "model": "google.gemma-3-12b-it"})()
    monkeypatch.delenv("PLANNER_MODEL", raising=False)
    assert investigator.health(App())["planner_model"] == "deepseek.v3.2"
    monkeypatch.setenv("PLANNER_MODEL", "some.other-model")
    assert investigator.health(App())["planner_model"] == "some.other-model"
    built = App()
    built._investigate_planner = type("P", (), {"model": "built.model"})()
    assert investigator.health(built)["planner_model"] == "built.model"


def test_health_caps_are_the_caps_a_run_reads_after_the_environment(monkeypatch):
    from agentic_reporting.agents.investigation import investigator, limits
    for var in limits.ENV.values():
        monkeypatch.delenv(var, raising=False)
    c = limits.caps()
    assert investigator.health_caps() == {"tasks_per_round": c.tasks_per_round, "rounds": c.rounds,
                                          "model_calls": c.model_calls, "usd": c.usd,
                                          "hard_stop_seconds": c.hard_stop_seconds}
    monkeypatch.setenv("INVESTIGATE_MAX_CALLS", "9")
    monkeypatch.setenv("INVESTIGATE_MAX_USD", "0.05")
    got = investigator.health_caps()
    assert got is not None and got["model_calls"] == 9 and got["usd"] == 0.05


def test_the_health_switch_is_read_from_either_shape():
    assert smoke.investigate_switch({"investigate": {"enabled": True, "planner_model": "x"}}) is True
    assert smoke.investigate_switch({"investigate": False}) is False
    assert smoke.investigate_switch({}) is None
    assert smoke.investigate_switch({"investigate": {"enabled": "yes"}}) is None


def test_an_http_error_is_a_failure():
    verdict, probs = smoke.investigation_problems(503, "application/json", [], None)
    assert verdict == "FAIL" and "HTTP 503" in probs[0]
