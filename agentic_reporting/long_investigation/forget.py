"""Forget a person's past cases, whether long investigations are on or off (ADR-0049).

    forget.everything(store, "u:<person>")          # -> how many cases were deleted

Nothing is written for a person who has no long job and no case.

**The mark.** A job that still runs or waits has no case yet: its case is made after the approval,
perhaps days after the person said "forget everything". So forgetting writes the time, and
``answer.keep`` keeps no case of a job that was asked before it. The mark is written BEFORE the
cases are deleted, and ``keep`` looks at it again AFTER it saved one. So whichever comes first, the
case of an old job is gone.

This module reads the store and nothing else, so the chat can use it without loading the feature.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime

from agentic_reporting.store.base import ORG, PutOptions, StateStore

KIND, MINE = "past_case", "my_case"        # the case, and the pointer under the person it came from
JOB = "long_job"                           # a job as it was asked (``records``)
MARK, MARK_KEY = "long_forgot", "everything"
MARK_DAYS = 400                            # longer than any record of a job is kept (long.yaml: keep_days)


def mark(store: StateStore, owner: str, now: float) -> None:
    at = datetime.fromtimestamp(now, UTC).isoformat(timespec="seconds")
    store.put(owner, MARK, MARK_KEY, {"at": at}, PutOptions(expires_at=int(now) + MARK_DAYS * 86400))


def is_forgotten(store: StateStore, owner: str, asked_at: str) -> bool:
    """True when ``owner`` said "forget everything" at or after ``asked_at`` (both in UTC, to the second)."""
    marked = store.get(owner, MARK, MARK_KEY)
    return marked is not None and asked_at <= marked["at"]


def mine(store: StateStore, owner: str) -> list[str]:
    """The ids of the cases that came from ``owner``, up to 200."""
    return [key for key, _ in store.query(owner, MINE, limit=200)]


def delete_rows(store: StateStore, case_id: str, owner: str) -> bool:
    """The case and its pointer. The pointer goes last: a repeat finds what is left."""
    gone = store.delete(ORG, KIND, case_id)
    store.delete(owner, MINE, case_id)
    return gone


def everything(store: StateStore, owner: str, now: float | None = None) -> int:
    """Mark the time and delete every case that came from ``owner``; without a job or a case there is
    nothing to forget, now or later. A row left in the search index
    names no case any more: it shows nothing, and the next search that meets it deletes it."""
    if not store.query(owner, JOB, limit=1) and not mine(store, owner):
        return 0
    mark(store, owner, time.time() if now is None else now)
    count = 0
    while found := mine(store, owner):
        for case_id in found:
            delete_rows(store, case_id, owner)
            count += 1
    return count
