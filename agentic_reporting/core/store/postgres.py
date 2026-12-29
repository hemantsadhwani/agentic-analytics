"""``PostgresStore``: the state interface over Postgres, with pgvector for ``nearest``.

The same state as the other stores, on a laptop or in CI, plus similarity search in SQL.

* One table, ``state``. The body is JSON **text**, not ``jsonb``: ``jsonb`` turns numbers into
  ``numeric``, so a float like ``1e300`` comes back as a 301-digit int. Text round-trips
  exactly, the same rule as DynamoDB. We never query inside a body, so nothing is lost.
* ``embedding`` is a pgvector ``vector`` copied from ``body["embedding"]`` on ``put``. No
  fixed size, so one table holds any embedding model (the price: no vector index; fine for
  a few hundred items per owner).
* Every statement has ``owner = %s`` in its WHERE clause, and every value is a parameter.
  Nothing a caller passes is pasted into SQL text.

Run ``setup()`` once per database: it creates the extension and the table. A connection is
opened per call, so the store is safe to share between threads. Needs ``psycopg`` 3 and a
server with pgvector.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

from agentic_reporting.core.store.base import (
    ADD,
    PUT,
    AddOptions,
    Hit,
    Item,
    PutOptions,
    apply_add,
    body_text,
    check_amounts,
    check_limit,
    check_names,
    check_vector,
    embedding_of,
    is_expired,
    rising_number,
)

DDL = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS state (
    owner      text   NOT NULL,      -- 'org' or 'u:<user id>': the partition
    kind       text   NOT NULL,
    key        text   NOT NULL,
    body       text   NOT NULL,      -- JSON text (not jsonb: see the module docstring)
    expires_at bigint,               -- unix seconds; NULL = never
    embedding  vector,               -- copy of body["embedding"], or NULL
    PRIMARY KEY (owner, kind, key)
);
"""
_LIVE = "(expires_at IS NULL OR expires_at > %s)"


def vector_text(v: list[float] | None) -> str | None:
    """A vector as pgvector's text form ``'[1.0,2.0]'``; cast with ``::vector`` in SQL."""
    return None if v is None else "[" + ",".join(repr(float(x)) for x in v) + "]"


class PostgresStore:
    def __init__(self, dsn: str, clock: Callable[[], float] = time.time) -> None:
        self.dsn = dsn
        self.clock = clock

    def _connect(self) -> Any:
        import psycopg
        return psycopg.connect(self.dsn)

    def setup(self) -> None:
        with self._connect() as conn:
            conn.execute(DDL)

    def put(self, owner: str, kind: str, key: str, body: dict[str, Any],
            options: PutOptions = PUT) -> bool:
        check_names(owner, kind, key)
        text, number = body_text(body), rising_number(body, options)
        sql = ("INSERT INTO state (owner, kind, key, body, expires_at, embedding) "
               "VALUES (%s, %s, %s, %s, %s, %s::vector) "
               "ON CONFLICT (owner, kind, key) DO UPDATE SET body = excluded.body, "
               "expires_at = excluded.expires_at, embedding = excluded.embedding")
        args: list[Any] = [owner, kind, key, text, options.expires_at, vector_text(embedding_of(body))]
        if options.create_only:
            # One statement, so it is atomic: insert, or replace only an EXPIRED row.
            sql += " WHERE state.expires_at IS NOT NULL AND state.expires_at <= %s"
            args.append(self.clock())
        elif number is not None:
            # One statement again: replace an expired row, or one with a lower number.
            sql += (" WHERE (state.expires_at IS NOT NULL AND state.expires_at <= %s) "
                    "OR COALESCE((state.body::jsonb ->> %s)::numeric < %s, true)")
            args += [self.clock(), options.rising, number]
        with self._connect() as conn:
            return conn.execute(sql, args).rowcount == 1

    def get(self, owner: str, kind: str, key: str) -> dict[str, Any] | None:
        check_names(owner, kind, key)
        with self._connect() as conn:
            row = conn.execute(f"SELECT body FROM state WHERE owner = %s AND kind = %s AND key = %s "
                               f"AND {_LIVE}", (owner, kind, key, self.clock())).fetchone()
        return None if row is None else json.loads(row[0])

    def query(self, owner: str, kind: str, *, newest_first: bool = True,
              limit: int = 50, after: str | None = None) -> list[Item]:
        check_names(owner, kind)
        limit = check_limit(limit)
        order, behind = ("DESC", "<") if newest_first else ("ASC", ">")   # literals, never user text
        # COLLATE "C": byte order, the same order SQLite, DynamoDB and Python use.
        with self._connect() as conn:
            rows = conn.execute(f"SELECT key, body FROM state WHERE owner = %s AND kind = %s AND {_LIVE} "
                                f'AND (%s::text IS NULL OR key COLLATE "C" {behind} %s) '
                                f'ORDER BY key COLLATE "C" {order} LIMIT %s',
                                (owner, kind, self.clock(), after, after, limit)).fetchall()
        return [(k, json.loads(b)) for k, b in rows]

    def delete(self, owner: str, kind: str, key: str) -> bool:
        check_names(owner, kind, key)
        with self._connect() as conn:
            rows = conn.execute("DELETE FROM state WHERE owner = %s AND kind = %s AND key = %s "
                                "RETURNING expires_at", (owner, kind, key)).fetchall()
        return bool(rows) and not is_expired(rows[0][0], self.clock())

    def add(self, owner: str, kind: str, key: str, amounts: dict[str, float],
            options: AddOptions = ADD) -> dict[str, float] | None:
        check_names(owner, kind, key)
        check_amounts(amounts, options.limits)
        now = self.clock()
        with self._connect() as conn:    # one transaction: committed on success, rolled back on error
            # Make sure the row exists, then lock it (FOR UPDATE). A second caller waits here
            # until we commit, so read-decide-write is atomic.
            conn.execute("INSERT INTO state (owner, kind, key, body) VALUES (%s, %s, %s, '{}') "
                         "ON CONFLICT (owner, kind, key) DO NOTHING", (owner, kind, key))
            body, old_exp = conn.execute(
                "SELECT body, expires_at FROM state WHERE owner = %s AND kind = %s AND key = %s FOR UPDATE",
                (owner, kind, key)).fetchone()
            live = not is_expired(old_exp, now)
            totals = apply_add(json.loads(body) if live else {}, amounts, options.limits)
            if totals is None:
                conn.rollback()          # changes nothing, not even the empty row
                return None
            keep = options.expires_at if options.expires_at is not None else (old_exp if live else None)
            conn.execute("UPDATE state SET body = %s, expires_at = %s, embedding = NULL "
                         "WHERE owner = %s AND kind = %s AND key = %s",
                         (json.dumps(totals), keep, owner, kind, key))
            return totals

    def nearest(self, owner: str, kind: str, vector: list[float], k: int = 3) -> list[Hit]:
        """pgvector's ``<=>`` (cosine distance) over one owner's items of one kind.

        Similarity = 1 - distance. pgvector stores 4-byte floats, so the similarity can differ
        from the plain-Python one in about the 7th digit.
        """
        check_names(owner, kind)
        k = check_vector(vector, k)
        q = vector_text([float(x) for x in vector])
        if all(float(x) == 0 for x in vector):
            return []                    # a zero vector has no direction: nothing is similar
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT key, body, 1 - (embedding <=> %s::vector) FROM state "
                f"WHERE owner = %s AND kind = %s AND {_LIVE} AND embedding IS NOT NULL "
                f"AND vector_dims(embedding) = %s AND vector_norm(embedding) > 0 "
                f"ORDER BY embedding <=> %s::vector, key COLLATE \"C\" LIMIT %s",
                (q, owner, kind, self.clock(), len(vector), q, k)).fetchall()
        return [(key, json.loads(b), float(s)) for key, b, s in rows]
