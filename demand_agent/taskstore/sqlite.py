"""The same table in one SQLite file, for a run on one machine and for the tests."""

from __future__ import annotations

import contextlib
import sqlite3
import threading
import time
from collections.abc import Iterator
from typing import Any

from demand_agent.taskstore.states import S, name
from demand_agent.taskstore.table import DAY_TTL_DAYS, Claims, Conflict, Entry, Row, Stale, Takeover

_DDL = """CREATE TABLE IF NOT EXISTS items (
    pk TEXT NOT NULL, sk TEXT NOT NULL, body TEXT, state TEXT, ver INTEGER, created TEXT,
    updated TEXT, ctx TEXT, lock TEXT, task_id TEXT, closed INTEGER, n INTEGER, ttl INTEGER,
    PRIMARY KEY (pk, sk))"""


class SqliteTable:
    """The same items and the same rules in one SQLite file (or ``:memory:``), for local mode.
    One lock and one ``BEGIN IMMEDIATE`` per write stand in for DynamoDB's conditions."""

    def __init__(self, path: str = ":memory:") -> None:
        self._lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.execute(_DDL)

    def read(self, task_id: str) -> Row | None:
        """The stored task, or None when there is none or it has expired."""
        with self._lock:
            r = self.db.execute("SELECT body, state, ver, created, ctx, lock, ttl, updated FROM "
                                "items WHERE pk = ? AND sk = 'task'", (f"task#{task_id}",)).fetchone()
        if r is None or r[6] < time.time():
            return None
        return Row(task_id, r[0], r[1], r[2], r[3], r[4] or "", r[5], r[7] or "")

    def _live(self, pk: str, sk: str, now: float) -> tuple[Any, ...] | None:
        r = self.db.execute("SELECT task_id, closed, n, ttl FROM items WHERE pk = ? AND sk = ?",
                            (pk, sk)).fetchone()
        return r if r is not None and r[3] >= now else None

    @contextlib.contextmanager
    def _transaction(self) -> Iterator[None]:
        """Everything inside happens together, or not at all."""
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def _claim(self, row: Row, ttl: int, claims: Claims, now: float, takeover: Takeover | None) -> None:
        """Claim the message, the series and month, and a place in the day; ``Conflict`` if one is taken."""
        message = self._live(f"msg#{claims.message}", "claim", now)
        if message is not None:
            raise Conflict("message", message[0])
        review = self._live(f"open#{claims.open}", "claim", now)
        if (review is not None and not review[1]
                and not (takeover is not None and review[0] == takeover.holder)):
            raise Conflict("open", review[0])
        day = self._live(f"day#{claims.day}", "count", now)
        accepted = day[2] if day else 0
        if accepted >= claims.cap:
            raise Conflict("cap")
        self.db.execute("INSERT OR REPLACE INTO items (pk, sk, task_id, ttl) VALUES (?, 'claim', ?, ?)",
                        (f"msg#{claims.message}", row.task_id, ttl))
        self.db.execute("INSERT OR REPLACE INTO items (pk, sk, task_id, closed, ttl) "
                        "VALUES (?, 'claim', ?, 0, ?)", (f"open#{claims.open}", row.task_id, ttl))
        self.db.execute("INSERT OR REPLACE INTO items (pk, sk, n, ttl) VALUES (?, 'count', ?, ?)",
                        (f"day#{claims.day}", accepted + 1, int(now + DAY_TTL_DAYS * 86400)))

    def _insert(self, row: Row, ttl: int) -> None:
        """The task itself, and its line in the index."""
        self.db.execute("INSERT INTO items (pk, sk, body, state, ver, created, updated, ctx,"
                        " lock, ttl) VALUES (?, 'task', ?, ?, ?, ?, ?, ?, ?, ?)",
                        (f"task#{row.task_id}", row.body, row.state, row.ver, row.created,
                         row.created, row.ctx, row.lock, ttl))
        self.db.execute("INSERT INTO items (pk, sk, task_id, state, ctx, updated, ttl) "
                        "VALUES ('index', ?, ?, ?, ?, ?, ?)",
                        (f"{row.created}#{row.task_id}", row.task_id, row.state, row.ctx,
                         row.created, ttl))

    def _update(self, old: Row, body: str, state: str, updated: str) -> bool:
        """The next version of a stored task and its index line. False, and nothing written, when its
        ``ver`` is no longer the one read."""
        changed = self.db.execute("UPDATE items SET body = ?, state = ?, ver = ?, updated = ? "
                                  "WHERE pk = ? AND sk = 'task' AND ver = ?",
                                  (body, state, old.ver + 1, updated, f"task#{old.task_id}", old.ver))
        if changed.rowcount != 1:
            return False
        self.db.execute("UPDATE items SET state = ?, updated = ? WHERE pk = 'index' AND sk = ?",
                        (state, updated, f"{old.created}#{old.task_id}"))
        return True

    def create(self, row: Row, ttl: int, claims: Claims | None, now: float,
               takeover: Takeover | None = None) -> None:
        """Store a new task with everything it claims, in one transaction. Raises ``Conflict``."""
        with self._transaction():
            if claims is not None:
                self._claim(row, ttl, claims, now, takeover)
            if self._live(f"task#{row.task_id}", "task", 0) is not None:
                raise Conflict("exists")
            self._insert(row, ttl)
            waiting = takeover.old if takeover is not None and claims is not None else None
            if waiting is not None and takeover is not None:
                canceled = name(S.TASK_STATE_CANCELED)
                if not self._update(waiting, takeover.body, canceled, takeover.updated):
                    raise Conflict("open", waiting.task_id)      # it changed: it holds the claim still

    def write(self, old: Row, body: str, state: str, updated: str, close_lock: bool) -> None:
        """Write the next version of a task, and close its open claim when it ends. Raises ``Stale``."""
        with self._transaction():
            if not self._update(old, body, state, updated):
                raise Stale(old.task_id)
            if close_lock and old.lock:
                self.db.execute("UPDATE items SET closed = 1 WHERE pk = ? AND sk = 'claim' AND "
                                "task_id = ?", (f"open#{old.lock}", old.task_id))

    def holder(self, kind: str, key: str) -> str | None:
        """The task that holds a claim (``msg`` or ``open``), or None."""
        with self._lock:
            r = self.db.execute("SELECT task_id FROM items WHERE pk = ? AND sk = 'claim'",
                                (f"{kind}#{key}",)).fetchone()
        return r[0] if r else None

    def index(self, now: float) -> list[Entry]:
        """Every live line of the index, newest first."""
        with self._lock:
            rows = self.db.execute("SELECT sk, task_id, state, ctx, updated FROM items WHERE "
                                   "pk = 'index' AND ttl >= ? ORDER BY sk DESC", (now,)).fetchall()
        return [Entry(*r) for r in rows]
