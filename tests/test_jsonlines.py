"""JSON lines stay whole when parallel agents write at the same moment (jsonlines.py).

Found on dev on 17 Dec 2026: ``print`` writes the text and the newline as two writes, so two
agent threads left one log event holding two span lines, and the trace reader lost both.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from agentic_reporting.core import jsonlines

ROOT = Path(__file__).resolve().parent.parent


class SlowStream:
    """A stream that writes one character at a time and lets other threads run in between:
    any two writes that are not kept apart come out mixed."""

    def __init__(self) -> None:
        self.chars: list[str] = []
        self.writes = 0

    def write(self, text: str) -> int:
        self.writes += 1
        for ch in text:
            self.chars.append(ch)
            time.sleep(0)
        return len(text)

    def flush(self) -> None:
        return None

    def lines(self) -> list[str]:
        return "".join(self.chars).splitlines()


def test_lines_from_many_threads_stay_whole() -> None:
    out, threads, per = SlowStream(), 8, 40

    def agent(n: int) -> None:
        for i in range(per):
            jsonlines.emit({"event": "span", "agent": n, "i": i, "pad": "x" * 50}, out)

    workers = [threading.Thread(target=agent, args=(n,)) for n in range(threads)]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    parsed = [json.loads(line) for line in out.lines()]       # raises on a merged line
    assert len(parsed) == threads * per
    assert sorted((r["agent"], r["i"]) for r in parsed) == [
        (n, i) for n in range(threads) for i in range(per)]


def test_one_line_is_one_write() -> None:
    out = SlowStream()
    jsonlines.emit({"a": 1, "when": object()}, out)            # default=str: never raises on a type
    assert out.writes == 1
    assert out.lines()[0].startswith('{"a": 1, "when": "<object object')


def test_stdout_is_looked_up_at_each_call(capsys) -> None:
    jsonlines.emit({"event": "x"})
    assert json.loads(capsys.readouterr().out) == {"event": "x"}


def test_a_forked_child_gets_a_fresh_lock() -> None:
    old = jsonlines._LOCK
    with old:                       # a thread of the parent holds it at the moment of the fork
        jsonlines._fresh_lock()     # what os.register_at_fork runs in the child
        try:
            assert jsonlines._LOCK is not old and jsonlines._LOCK.acquire(timeout=1)
            jsonlines._LOCK.release()
        finally:
            jsonlines._LOCK = old


def test_no_log_line_is_written_with_print() -> None:
    """A log line (one JSON object for CloudWatch) goes through jsonlines.emit. Pretty-printed
    JSON for a person at a terminal (``indent=``) may still use print."""
    found = []
    for folder in ("agentic_reporting", "demand_agent", "forecasting"):
        for path in (ROOT / folder).rglob("*.py"):
            if "build" in path.relative_to(ROOT).parts:
                continue
            for n, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if re.search(r"print\(json\.dumps\(", text) and "indent=" not in text:
                    found.append(f"{path.relative_to(ROOT)}:{n}")
    assert found == []
