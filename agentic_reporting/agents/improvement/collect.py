"""Step 1, on AWS: read the last nights' feedback files and keep the failures. Code only.

    found = collect(blobs, last_day, days=7)
    found.failures, found.unreadable

A file is ``feedback/YYYY-MM-DD.jsonl``, written by ``core/feedback_export.py``: one ``Feedback`` record on a
line. The Operations records give the trace of a failure (``trace_of``): the steps, times and errors, never a
question or an answer.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from agentic_reporting.core import ops
from agentic_reporting.core.blobs import BlobStore
from agentic_reporting.core.feedback_export import FOLDER
from agentic_reporting.core.feedback_record import Feedback, from_json_line
from agentic_reporting.core.store.base import shard_owner

DAYS = 7
FAILURES = frozenset({"reject", "edit", "thumb_down", "correction", "check_failed", "repair_used",
                      "limit_hit"})
FAILED_REASONS = frozenset({("refused", "not_understood"), ("outcome", "not_the_cause")})


@dataclass(frozen=True)
class Collected:
    """The failures of some days, and how many lines were no feedback record."""

    failures: list[Feedback]
    unreadable: int


def is_failure(record: Feedback) -> bool:
    """True when an agent did something wrong. A guard that refused an unsafe text did its work."""
    if record.agent is None:                    # about code, such as the watcher: no prompt to repair
        return False
    return record.signal in FAILURES or (record.signal, record.reason) in FAILED_REASONS


def collect(blobs: BlobStore, last_day: date, days: int = DAYS) -> Collected:
    """The failures of ``days`` days, up to and with ``last_day``. A day without a file has none."""
    failures: list[Feedback] = []
    unreadable = 0
    for back in range(days):
        data = blobs.get(f"{FOLDER}/{last_day - timedelta(days=back)}.jsonl")
        for line in (data or b"").decode("utf-8").splitlines():
            record = _record(line)
            if record is None:
                unreadable += 1
            elif is_failure(record):
                failures.append(record)
    return Collected(failures, unreadable)


def _record(line: str) -> Feedback | None:
    try:
        return from_json_line(line)
    except ValueError:
        return None


def trace_of(store: Any, trace_id: str) -> dict[str, Any] | None:
    """The trace of one answer from the Operations records, or None when it is gone (kept 7 days)."""
    for part in range(ops.SHARDS):
        for _, body in store.query(shard_owner(part), ops.TRACE_KIND, newest_first=True, limit=ops.SCAN):
            if body.get("trace_id") == trace_id:
                return body
    return None
