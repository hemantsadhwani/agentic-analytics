"""One JSON log line per step, tagged with the caller's trace id and the task id.

    log("opened", trace_id, task_id, series="total", period="2013-06")
    # {"at": "...", "event": "demand_opened", "trace_id": "...", "task_id": "...", ...}

The sales assistant sends its own trace id in every request and logs it too, so one log query
on ``trace_id`` joins both agents' lines. Nothing secret goes in a line: never a token, never a
request header, never a stack trace (the error's type and a short message only).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import agentic_reporting.core.jsonlines as jsonlines


def log(event: str, trace_id: str | None, task_id: str | None, **fields: Any) -> None:
    jsonlines.emit({"at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "event": f"demand_{event}", "trace_id": trace_id, "task_id": task_id,
                    **fields})


def short_error(exc: BaseException) -> str:
    """The error's type and the first line of its text, cut short: enough to search the code."""
    first = (str(exc).splitlines() or [""])[0]
    return f"{type(exc).__name__}: {first[:160]}"
