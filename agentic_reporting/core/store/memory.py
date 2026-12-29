"""``MemoryStore``: the state interface over a dict and a lock. For tests and one-process demos.

Bodies are kept as JSON text, not as the caller's dict, so a caller that changes its dict
after ``put`` cannot change the stored item, and every body passes the same JSON check as
the other back ends.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from typing import Any

from agentic_reporting.core.store.base import (
    ADD,
    PUT,
    AddOptions,
    BruteForceNearest,
    Item,
    PutOptions,
    apply_add,
    body_text,
    check_amounts,
    check_limit,
    check_names,
    is_expired,
    rising_number,
)


class MemoryStore(BruteForceNearest):
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self.clock = clock
        self._items: dict[tuple[str, str, str], tuple[str, int | None]] = {}   # -> (json, expires)
        self._lock = threading.Lock()

    def _live(self, ident: tuple[str, str, str]) -> tuple[str, int | None] | None:
        """The item if present and not expired; an expired item is dropped here (lazily)."""
        row = self._items.get(ident)
        if row is not None and is_expired(row[1], self.clock()):
            del self._items[ident]
            return None
        return row

    def put(self, owner: str, kind: str, key: str, body: dict[str, Any],
            options: PutOptions = PUT) -> bool:
        check_names(owner, kind, key)
        text, number = body_text(body), rising_number(body, options)
        with self._lock:
            live = self._live((owner, kind, key))
            if options.create_only and live is not None:
                return False
            if number is not None and live is not None:
                held = json.loads(live[0]).get(options.rising)
                if held is not None and held >= number:
                    return False
            self._items[(owner, kind, key)] = (text, options.expires_at)
            return True

    def get(self, owner: str, kind: str, key: str) -> dict[str, Any] | None:
        check_names(owner, kind, key)
        with self._lock:
            row = self._live((owner, kind, key))
        return None if row is None else json.loads(row[0])

    def query(self, owner: str, kind: str, *, newest_first: bool = True,
              limit: int = 50, after: str | None = None) -> list[Item]:
        check_names(owner, kind)
        limit = check_limit(limit)
        with self._lock:
            mine = [k for (o, kd, k) in list(self._items) if o == owner and kd == kind]
            rows = [(k, r) for k in mine if (r := self._live((owner, kind, k))) is not None]
        rows.sort(key=lambda kr: kr[0], reverse=newest_first)
        if after is not None:
            rows = [(k, r) for k, r in rows if (k < after if newest_first else k > after)]
        return [(k, json.loads(r[0])) for k, r in rows[:limit]]

    def delete(self, owner: str, kind: str, key: str) -> bool:
        check_names(owner, kind, key)
        with self._lock:
            if self._live((owner, kind, key)) is None:
                return False
            del self._items[(owner, kind, key)]
            return True

    def add(self, owner: str, kind: str, key: str, amounts: dict[str, float],
            options: AddOptions = ADD) -> dict[str, float] | None:
        check_names(owner, kind, key)
        check_amounts(amounts, options.limits)
        with self._lock:      # read, decide and write under one lock: that is the atomicity
            row = self._live((owner, kind, key))
            current = json.loads(row[0]) if row else {}
            totals = apply_add(current, amounts, options.limits)
            if totals is None:
                return None
            keep = options.expires_at if options.expires_at is not None else (row[1] if row else None)
            self._items[(owner, kind, key)] = (json.dumps(totals), keep)
            return totals
