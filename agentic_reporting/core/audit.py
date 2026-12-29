"""The audit log: one row per report decision, on the state store (ADR-0003, ADR-0024).

A row is written when a report is published (approved at the gate, or auto-published with
``--no-gate``) and when it is rejected. It records what was decided, who started the run,
who decided, on which spec version, with which model, at what cost, and how many numbers
the checker verified.

Where it lives: owner ``org`` (a shared record, ADR-0019), kind ``audit``, key = the thread
id. It is written with ``PutOptions(create_only=True)``. LangGraph may replay a node after a crash, and
a replay must not write a second row for the same decision. ``create_only`` is that rule,
and it holds on every back end (memory, SQLite, DynamoDB, Postgres).

Newest first: ``query`` orders by key, and the key is the thread, not the time. So each row
also gets a small time-index item (kind ``audit_time``, key ``<created_at>|<thread>``).
``recent`` reads the index newest first, then fetches each row. A store query returns at most
200 items (``store.base.MAX_LIMIT``), so ``recent`` shows at most the newest 200 rows.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from agentic_reporting.core.store.base import MAX_LIMIT, ORG, PutOptions, StateStore

KIND = "audit"
TIME_KIND = "audit_time"
COLUMNS = ("thread", "spec", "spec_version", "provider", "model", "usd", "llm_calls",
           "sections", "numbers_checked", "unverified", "decision", "started_by", "decided_by",
           "note", "published_path", "created_at")
OPTIONAL = ("published_path", "note")       # None for a rejection / no note


def record(store: StateStore, row: dict[str, Any]) -> bool:
    """Write one audit row. Returns False if this thread already has one (a replay).

    The time-index item is written even on a replay: if a crash came between the two
    writes, the replay heals the index. On a replay it uses the time of the row already
    stored, never the replay's own time, so a thread never gets a second index item.
    """
    values = {**row, "created_at": row.get("created_at")
              or datetime.now(UTC).isoformat(timespec="seconds")}
    missing = [c for c in COLUMNS if c not in values and c not in OPTIONAL]
    if missing:
        raise ValueError(f"audit row missing {missing}")
    body = {c: values.get(c) for c in COLUMNS}
    created = store.put(ORG, KIND, body["thread"], body, PutOptions(create_only=True))
    stored = body if created else (find(store, body["thread"]) or body)
    store.put(ORG, TIME_KIND, f"{stored['created_at']}|{body['thread']}",
              {"thread": body["thread"]}, PutOptions(create_only=True))
    return created


def find(store: StateStore, thread: str) -> dict[str, Any] | None:
    """The audit row of one thread, or None if it has no decision yet."""
    return store.get(ORG, KIND, thread)


def recent(store: StateStore, limit: int = 20) -> list[dict[str, Any]]:
    """Newest audit rows first, at most ``min(limit, 200)``."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for _, ref in store.query(ORG, TIME_KIND, newest_first=True, limit=min(limit, MAX_LIMIT)):
        thread = ref.get("thread")
        row = find(store, thread) if thread and thread not in seen else None
        if row is not None:
            seen.add(thread)
            out.append(row)
    return out
