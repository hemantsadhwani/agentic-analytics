"""One JSON line on stdout, written whole (stdlib only).

Every JSON line the product writes goes through ``emit``: log events, span lines (tracing, ADR-0037)
and metric lines. CloudWatch makes one log event per line, and a log query or ``infra/trace_show.py``
parses each event as one JSON object.

Why not ``print``: it writes the text and the newline as two writes. An investigation runs its
agents on threads, so two threads can finish a step at the same moment and leave
``{...}{...}\\n\\n``: one event holding two lines, which no reader can parse, so both are lost.
Seen on dev on 17 Dec 2026: three merged events in one investigation, six spans gone. Here each
line is ONE write under ONE lock for the whole process, then a flush.

The demand worker forks one process per CPU. A fork while another thread holds the lock would
leave the child's copy locked for ever, so the child gets a fresh lock.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from typing import Any

_LOCK = threading.Lock()


def _fresh_lock() -> None:
    global _LOCK
    _LOCK = threading.Lock()


if hasattr(os, "register_at_fork"):        # not on Windows, which has no fork
    os.register_at_fork(after_in_child=_fresh_lock)


def emit(record: dict[str, Any], stream: Any = None) -> None:
    """Write ``record`` as one JSON line on ``stream`` (stdout, looked up at call time)."""
    text = json.dumps(record, default=str) + "\n"
    out = stream or sys.stdout
    with _LOCK:
        out.write(text)
        out.flush()
