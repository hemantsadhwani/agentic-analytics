"""A person's threads in the state store: find, list and delete. A thread is one conversation."""

from __future__ import annotations

from typing import Any

from agentic_reporting.core.store import StateStore
from agentic_reporting.core.store.base import PutOptions

KEEP_DAYS = 90                # a thread, its turns and past questions, counted from their last write
NO_THREAD = ("There is no thread with that id among your threads. Leave out --thread (or "
             "use --new-thread) to start a new one.")


def expiry(now: float) -> PutOptions:
    """Conversations are deleted ``KEEP_DAYS`` after their last use; saved terms never are."""
    return PutOptions(expires_at=int(now) + KEEP_DAYS * 86400)


def turn_key(thread: str, n: int) -> str:
    """The key of turn ``n`` of a thread in the state store."""
    return f"{thread}.{n:04d}"


def get_thread(store: StateStore, owner: str, thread: str) -> dict[str, Any] | None:
    """The caller's own thread, or None. A bad id is simply not found."""
    try:
        return store.get(owner, "thread", thread)
    except ValueError:
        return None


def threads(store: StateStore, owner: str) -> list[tuple[str, dict[str, Any]]]:
    """The caller's threads, newest update first (at most 200)."""
    items = store.query(owner, "thread", limit=200)
    return sorted(items, key=lambda kb: kb[1].get("updated_at", ""), reverse=True)


def delete_thread(store: StateStore, owner: str, thread: str) -> bool:
    """Delete one of the caller's threads with its turns. False when there is no such thread."""
    body = get_thread(store, owner, thread)
    if body is None:
        return False
    for n in range(1, int(body.get("turns", 0)) + 1):
        store.delete(owner, "turn", turn_key(thread, n))
    return store.delete(owner, "thread", thread)
