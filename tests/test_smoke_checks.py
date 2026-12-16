"""The smoke test's newer checks (``infra/smoke.py``), offline and with the standard library only.

* ``--demand`` (ADR-0036): the demand agent's public card names ``review-forecast``, a task call
  without a token answers 401, and the sales assistant's ``/api/reviews`` says ``available``.
  Proved against a real HTTP server on this machine that plays the agent and the site; the real
  agent and CloudFront are proved only by dev's smoke test.
* The investigation check (ADR-0035) now fails when any task of the final plan ended ``failed``,
  even though the run answered.
"""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "infra"))
import smoke  # noqa: E402

# --- --demand -------------------------------------------------------------------------------------

CARD = {"name": "Demand-planning agent", "skills": [{"id": "review-forecast", "name": "Review a forecast"}]}


class FakeAgentAndSite(BaseHTTPRequestHandler):
    """Answers like the deployed pieces would. ``behave`` switches one answer to a wrong one."""

    behave: dict[str, Any] = {}
    seen: list[tuple[str, str, dict[str, str], bytes]] = []

    def _send(self, code: int, body: object, ctype: str = "application/json") -> None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802 (http.server's name)
        self.seen.append(("GET", self.path, dict(self.headers), b""))
        if self.path == "/.well-known/agent-card.json":
            self._send(*self.behave.get("card", (200, CARD)))
        elif self.path == "/api/reviews?series_id=total&period=2013-06":
            self._send(*self.behave.get("reviews", (200, {"available": True, "reviews": []})))
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        body = self.rfile.read(int(self.headers.get("content-length") or 0))
        self.seen.append(("POST", self.path, dict(self.headers), body))
        has_token = (self.headers.get("authorization") or "").startswith("Bearer ")
        self._send(*self.behave.get("task", (200, {"jsonrpc": "2.0", "id": 1, "result": {}}) if has_token
                                    else (401, {"error": "a bearer token is required"})))

    def log_message(self, *a: Any) -> None:
        return None


@pytest.fixture
def server():
    FakeAgentAndSite.behave = {}
    FakeAgentAndSite.seen = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeAgentAndSite)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        t.join(5)


def test_demand_checks_pass_over_real_http_and_send_the_right_call(server: str, tmp_path: Path,
                                                                    capsys: pytest.CaptureFixture) -> None:
    summary = tmp_path / "summary.md"
    assert smoke.demand_main(server + "/", server, summary) is False   # a trailing slash is fine
    out = capsys.readouterr().out
    assert out.count("[ok] demand agent") == 3 and "FAIL" not in out
    post = next(s for s in FakeAgentAndSite.seen if s[0] == "POST")
    headers = {k.lower(): v for k, v in post[2].items()}
    assert headers["a2a-version"] == "1.0" and "authorization" not in headers   # no credentials
    assert json.loads(post[3]) == {"jsonrpc": "2.0", "id": 1, "method": "GetTask",
                                   "params": {"id": "does-not-exist"}}
    assert "Demand agent" in summary.read_text(encoding="utf-8")


@pytest.mark.parametrize("behave, needle", [
    ({"card": (200, {"skills": [{"id": "something-else"}]})}, "not 'review-forecast'"),
    ({"card": (404, {"error": "not found"})}, "HTTP 404"),
    ({"card": (200, b"<html>", "text/html")}, "not JSON"),
    ({"task": (200, {"jsonrpc": "2.0", "id": 1, "result": {}})}, "expected 401"),
    ({"task": (403, {"error": "forbidden"})}, "HTTP 403"),
    ({"reviews": (200, {"available": False})}, "available is False"),
    ({"reviews": (404, {"message": "Not Found"})}, "HTTP 404"),
])
def test_each_wrong_answer_fails_the_demand_check(server: str, behave: dict, needle: str,
                                                  capsys: pytest.CaptureFixture) -> None:
    FakeAgentAndSite.behave = behave
    assert smoke.demand_main(server, server, None) is True
    out = capsys.readouterr().out
    assert out.count("[FAIL]") == 1 and needle in out, out


def test_the_demand_check_runs_only_when_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    """Opt-in, like --site: a stack without the agent (an older release) is smoke tested as before."""
    monkeypatch.setattr(smoke, "call", lambda url, body=None, timeout=35.0: (200, {"enabled": True}))
    monkeypatch.setattr(smoke, "served_by_service", lambda url: True)
    seen: list[tuple[str, str]] = []
    monkeypatch.setattr(smoke, "demand_main",
                        lambda agent, base, summary: seen.append((agent, base)) or False)
    smoke.main(["https://site.example/", "--no-forecast"])
    assert seen == []
    smoke.main(["https://site.example/", "--no-forecast", "--demand", "https://agent.example/"])
    assert seen == [("https://agent.example/", "https://site.example")]


# --- investigations: a failed task fails the check -------------------------------------------------


def _events(tasks: list[dict]) -> list[dict]:
    plan = {"type": "plan", "status": "done", "plan_by": "planner", "tasks": tasks}
    working = {"type": "working", "route": "investigate"}
    findings = [{"type": "finding", "task_id": t["id"]} for t in tasks if t["status"] == "done"]
    return [
        {"type": "RUN_STARTED"},
        *[e for t in tasks for e in (
            {"type": "SUBAGENT_STARTED"},
            {"type": "SUBAGENT_FINISHED" if t["status"] == "done" else "SUBAGENT_ERROR"})],
        {"type": "STATE_SNAPSHOT", "snapshot": {"status": "working", "blocks": [plan]}},
        {"type": "STATE_SNAPSHOT", "snapshot": {"status": "answered", "blocks": [working, plan, *findings]}},
        {"type": "RUN_FINISHED"},
    ]


def _task(i: int, status: str, note: str = "") -> dict:
    return {"id": f"t{i}", "agent": "sales", "label": "Sales analyst", "status": status, "note": note}


def test_an_answered_investigation_with_every_task_done_passes() -> None:
    events = _events([_task(1, "done"), _task(2, "done"), _task(3, "skipped")])
    assert smoke.investigation_problems(200, "text/event-stream", events, True) == ("ok", [])


def test_an_answered_investigation_with_a_failed_task_fails() -> None:
    """The hole this closes: the writer answers from the agents that worked, so status
    "answered" and two findings passed even when one agent had failed."""
    events = _events([_task(1, "done"), _task(2, "done"),
                      _task(3, "failed", "the documents index was missing")])
    verdict, probs = smoke.investigation_problems(200, "text/event-stream", events, True)
    assert verdict == "FAIL"
    assert probs == ["task t3 (Sales analyst) failed: the documents index was missing"]


def test_failed_task_problems_reads_only_the_plan_blocks() -> None:
    final = {"blocks": [{"type": "finding", "status": "failed"}, "not a block",
                        {"type": "plan", "tasks": [_task(1, "failed"), {"id": "t2", "agent": "forecast",
                                                                       "status": "failed"}, "junk"]}]}
    assert smoke.failed_task_problems(final) == ["task t1 (Sales analyst) failed",
                                                 "task t2 (forecast) failed"]
    assert smoke.failed_task_problems({}) == []
