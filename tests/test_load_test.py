"""infra/load_test.py against a local stub server only: never a real site.

The stub answers 200, except every third request, which gets 429 (the throttle a real stack
sends). The load test must count both, order its percentiles, post the question to /api/ask,
count a refused connection as "error", and refuse a non-https host and caps above the limits."""

from __future__ import annotations

import json
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "infra"))

import load_test  # noqa: E402


class Stub(BaseHTTPRequestHandler):
    lock = threading.Lock()
    seen = 0
    bodies: list[tuple[str, str, dict]] = []

    def _answer(self) -> None:
        with Stub.lock:
            Stub.seen += 1
            n = Stub.seen
        status = 429 if n % 3 == 0 else 200
        payload = json.dumps({"n": n}).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:  # noqa: N802 (http.server's name)
        with Stub.lock:
            Stub.bodies.append(("GET", self.path, {}))
        self._answer()

    def do_POST(self) -> None:  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        with Stub.lock:
            Stub.bodies.append(("POST", self.path, body))
        self._answer()

    def log_message(self, *args) -> None:  # keep the test output quiet
        pass


@pytest.fixture
def stub():
    Stub.seen, Stub.bodies = 0, []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)  # port 0: a free port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_counts_each_status_and_orders_the_percentiles(stub: str, capsys, tmp_path: Path) -> None:
    out = tmp_path / "load.json"
    code = load_test.main([stub, "--path", "/api/health", "--requests", "30", "--concurrency", "6",
                           "--out", str(out)])
    assert code == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed == json.loads(out.read_text(encoding="utf-8"))
    assert printed["target"] == f"{stub}/api/health" and printed["method"] == "GET"
    assert printed["requests"] == 30 and printed["concurrency"] == 6
    assert printed["status_counts"] == {"200": 20, "429": 10}  # every third of 30
    s = printed["seconds"]
    assert 0 <= s["p50"] <= s["p95"] <= s["max"] and printed["wall_seconds"] > 0
    assert {(m, p) for m, p, _ in Stub.bodies} == {("GET", "/api/health")}


def test_ask_posts_the_question_to_api_ask(stub: str, capsys) -> None:
    assert load_test.main([stub + "/", "--ask", "Sales by month, 2013", "--requests", "4",
                           "--concurrency", "2"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["target"] == f"{stub}/api/ask" and printed["method"] == "POST"
    assert sum(printed["status_counts"].values()) == 4
    assert Stub.bodies == [("POST", "/api/ask", {"question": "Sales by month, 2013"})] * 4


def test_no_http_answer_counts_as_error(capsys) -> None:
    with socket.socket() as s:  # a port that was free a moment ago: nothing listens on it
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    assert load_test.main([f"http://127.0.0.1:{port}", "--requests", "3", "--concurrency", "3",
                           "--timeout", "5"]) == 0
    assert json.loads(capsys.readouterr().out)["status_counts"] == {"error": 3}


@pytest.mark.parametrize("url", ["http://example.com", "ftp://localhost", "http://10.0.0.1:8080",
                                 "example.com"])
def test_refuses_a_host_that_is_not_https_unless_local(url: str, capsys) -> None:
    with pytest.raises(SystemExit) as e:
        load_test.main([url, "--requests", "1"])
    err = capsys.readouterr().err
    assert e.value.code == 2 and ("only https" in err or "no host" in err)


@pytest.mark.parametrize("args, word", [(["--requests", "201"], "--requests"),
                                        (["--requests", "0"], "--requests"),
                                        (["--concurrency", "21"], "--concurrency"),
                                        (["--concurrency", "0"], "--concurrency")])
def test_refuses_more_than_the_caps(args: list[str], word: str, capsys) -> None:
    with pytest.raises(SystemExit) as e:
        load_test.main(["https://dxxxx.cloudfront.net", *args])  # refused before any request
    assert e.value.code == 2 and word in capsys.readouterr().err


def test_the_caps_the_local_exception_and_the_percentile() -> None:
    assert (load_test.MAX_REQUESTS, load_test.MAX_CONCURRENCY) == (200, 20)
    assert load_test.target_problem("https://dxxxx.cloudfront.net") is None
    assert load_test.target_problem("http://localhost:8000") is None
    assert load_test.percentile([3.0, 1.0, 2.0, 4.0], 50) == 2.0 and load_test.percentile([1.0], 95) == 1.0
