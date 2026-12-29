"""``SqliteStore``: the state interface over one SQLite file. The local default.

One table, one row per item. A new connection is opened for every call, so the store is safe
to share between threads without a lock of our own: SQLite's file lock does the work.
Standard library only.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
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

DDL = """
CREATE TABLE IF NOT EXISTS state (
    owner      TEXT NOT NULL,      -- 'org' or 'u:<user id>': the partition
    kind       TEXT NOT NULL,
    key        TEXT NOT NULL,
    body       TEXT NOT NULL,      -- JSON text
    expires_at INTEGER,            -- unix seconds; NULL = never
    PRIMARY KEY (owner, kind, key)
)
"""
_LIVE = "(expires_at IS NULL OR expires_at > ?)"


class SqliteStore(BruteForceNearest):
    def __init__(self, path: str | Path, clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path)
        self.clock = clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.execute(DDL)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        # isolation_level=None: we say BEGIN ourselves, so a transaction is where we can see it.
        conn = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
        try:
            yield conn
        finally:
            conn.close()

    def put(self, owner: str, kind: str, key: str, body: dict[str, Any],
            options: PutOptions = PUT) -> bool:
        check_names(owner, kind, key)
        text, number = body_text(body), rising_number(body, options)
        if number is not None:
            # One statement, so it is atomic: insert, or replace an expired row or one with a lower number.
            sql = ("INSERT INTO state (owner, kind, key, body, expires_at) VALUES (?, ?, ?, ?, ?) "
                   "ON CONFLICT (owner, kind, key) DO UPDATE SET body = excluded.body, "
                   "expires_at = excluded.expires_at "
                   "WHERE (state.expires_at IS NOT NULL AND state.expires_at <= ?) "
                   "OR COALESCE(json_extract(state.body, '$.' || ?) < ?, 1)")
            args: tuple[Any, ...] = (owner, kind, key, text, options.expires_at, self.clock(),
                                     options.rising, number)
        elif options.create_only:
            # One statement, so it is atomic: insert, or replace only an EXPIRED row.
            sql = ("INSERT INTO state (owner, kind, key, body, expires_at) VALUES (?, ?, ?, ?, ?) "
                   "ON CONFLICT (owner, kind, key) DO UPDATE SET body = excluded.body, "
                   "expires_at = excluded.expires_at "
                   "WHERE state.expires_at IS NOT NULL AND state.expires_at <= ?")
            args = (owner, kind, key, text, options.expires_at, self.clock())
        else:
            sql = ("INSERT INTO state (owner, kind, key, body, expires_at) VALUES (?, ?, ?, ?, ?) "
                   "ON CONFLICT (owner, kind, key) DO UPDATE SET body = excluded.body, "
                   "expires_at = excluded.expires_at")
            args = (owner, kind, key, text, options.expires_at)
        with self._conn() as c:
            return c.execute(sql, args).rowcount == 1

    def get(self, owner: str, kind: str, key: str) -> dict[str, Any] | None:
        check_names(owner, kind, key)
        with self._conn() as c:
            row = c.execute(f"SELECT body FROM state WHERE owner = ? AND kind = ? AND key = ? AND {_LIVE}",
                            (owner, kind, key, self.clock())).fetchone()
        return None if row is None else json.loads(row[0])

    def query(self, owner: str, kind: str, *, newest_first: bool = True,
              limit: int = 50, after: str | None = None) -> list[Item]:
        check_names(owner, kind)
        limit = check_limit(limit)
        order, behind = ("DESC", "<") if newest_first else ("ASC", ">")   # literals, never user text
        with self._conn() as c:
            rows = c.execute(f"SELECT key, body FROM state WHERE owner = ? AND kind = ? AND {_LIVE} "
                             f"AND (? IS NULL OR key {behind} ?) ORDER BY key {order} LIMIT ?",
                             (owner, kind, self.clock(), after, after, limit)).fetchall()
        return [(k, json.loads(b)) for k, b in rows]

    def delete(self, owner: str, kind: str, key: str) -> bool:
        check_names(owner, kind, key)
        with self._conn() as c:
            # One statement. An expired row is removed too, but it does not count: it was gone.
            rows = c.execute("DELETE FROM state WHERE owner = ? AND kind = ? AND key = ? "
                             "RETURNING expires_at", (owner, kind, key)).fetchall()
        return bool(rows) and not is_expired(rows[0][0], self.clock())

    def add(self, owner: str, kind: str, key: str, amounts: dict[str, float],
            options: AddOptions = ADD) -> dict[str, float] | None:
        check_names(owner, kind, key)
        check_amounts(amounts, options.limits)
        with self._conn() as c:
            # BEGIN IMMEDIATE takes the write lock before we read, so no other writer can slip
            # in between our read and our write. That makes read-decide-write atomic.
            c.execute("BEGIN IMMEDIATE")
            try:
                row = c.execute("SELECT body, expires_at FROM state WHERE owner = ? AND kind = ? "
                                f"AND key = ? AND {_LIVE}",
                                (owner, kind, key, self.clock())).fetchone()
                totals = apply_add(json.loads(row[0]) if row else {}, amounts, options.limits)
                if totals is None:
                    c.execute("ROLLBACK")
                    return None
                keep = options.expires_at if options.expires_at is not None else (row[1] if row else None)
                c.execute("INSERT INTO state (owner, kind, key, body, expires_at) VALUES (?, ?, ?, ?, ?) "
                          "ON CONFLICT (owner, kind, key) DO UPDATE SET body = excluded.body, "
                          "expires_at = excluded.expires_at",
                          (owner, kind, key, json.dumps(totals), keep))
                c.execute("COMMIT")
                return totals
            except BaseException:
                if c.in_transaction:
                    c.execute("ROLLBACK")
                raise
