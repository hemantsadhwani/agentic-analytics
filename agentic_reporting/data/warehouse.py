"""Where a question's numbers are read: Aurora DSQL, one schema for each published version (ADR-0050).

The app opens a small SQLite file, as before. When that file is a **names file** it holds every table's
columns and all the names (products, stores, places), but no sales row. It says which version it
belongs to, and the numbers of that version are in the warehouse:

    question -> SQL -> checked against the names file -> translated -> Aurora DSQL

SQLite checks the query first, on the names file, with the same locks and the same error messages as
when it held the data. Only then does the translated query run. So names and numbers always belong to
the same version: one file names both.

``SALES_WAREHOUSE_URL``: ``dsql://<reader role>@<cluster endpoint>``, or ``postgresql://...`` in tests.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

PUBLISHED = "_published"            # the names file's one extra table: which schema holds the numbers
KEEP_SECONDS = 50 * 60              # Aurora DSQL closes a connection after 60 minutes
OPEN_SECONDS, OPEN_TRIES = 4, 3     # to open one connection
TRIES = 4                           # of one statement, when the tables have just changed
_KIND_OF_TYPE = {"INTEGER": "whole", "INT": "whole", "REAL": "real", "TEXT": "text",
                 "": "text"}        # no type: a constant of a view, such as FactSales.Channel
BIGGEST_KEPT = 1_000                # rows of one answer that is kept in memory
KEEP_IDLE = 8                       # an investigation asks up to six questions at once


@dataclass(frozen=True)
class Target:
    """Where the query runs: the schema of the live version, every column in it (lower case) with its
    kind of value, and the most rows to return."""
    schema: str
    columns: Mapping[str, str | None]
    row_limit: int


class WarehouseUnavailable(sqlite3.OperationalError):
    """The warehouse did not answer. The question fails; no number is made up."""


def schema_of(names: sqlite3.Connection) -> str | None:
    """The warehouse schema this names file belongs to, or None when the file holds the data itself."""
    marked = names.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (PUBLISHED,)).fetchone()
    return names.execute(f"SELECT schema FROM {PUBLISHED}").fetchone()[0] if marked else None


def column_kinds(names: sqlite3.Connection) -> dict[str, str | None]:
    """Every column of every table and view, in lower case: ``whole``, ``real`` or ``text``, or None when
    two tables use the name for different things."""
    rows = names.execute("SELECT DISTINCT lower(c.name), upper(c.type) FROM sqlite_master AS t, "
                         "pragma_table_info(t.name) AS c WHERE t.type IN ('table', 'view')")
    kinds: dict[str, str | None] = {}
    for name, declared in rows:
        kind = _KIND_OF_TYPE.get(declared)
        kinds[name] = kind if kinds.get(name, kind) == kind else None
    return kinds


def read_rows(sql: str, target: Target, values: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
    """The rows of a checked query, as SQLite would give them: plain numbers and text. ``values`` fill
    the query's ``?`` marks, in order."""
    import psycopg

    from agentic_reporting.data.postgres_sql import (
        to_postgres,  # here: only an app with a warehouse needs sqlglot
    )
    translated = to_postgres(sql, target, values)
    question = f"{os.environ.get('SALES_WAREHOUSE_URL')} {translated}"
    if (kept := ANSWERS.get(question)) is not None:
        return list(kept)
    try:
        rows = again_after_a_change(lambda: _fetch(translated))
    except psycopg.OperationalError as error:
        raise WarehouseUnavailable(f"the sales warehouse did not answer: {error}") from error
    except psycopg.Error as error:
        raise sqlite3.DatabaseError(str(error).split("\n")[0]) from error
    answer = [tuple(_plain(value) for value in row) for row in rows]
    ANSWERS.put(question, answer)
    return list(answer)


class Answers:
    """The newest answers. A published version never changes, and its schema is named in every query, so the
    same query has the same answer. One investigation asks 46 queries, and only 20 of them are different."""

    def __init__(self, size: int = 500, seconds: float = 600) -> None:
        self.size, self.seconds = size, seconds
        self._kept: OrderedDict[str, tuple[float, list[tuple[Any, ...]]]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, question: str) -> list[tuple[Any, ...]] | None:
        with self._lock:
            found = self._kept.get(question)
        return found[1] if found and time.monotonic() - found[0] < self.seconds else None

    def put(self, question: str, rows: list[tuple[Any, ...]]) -> None:
        if len(rows) > BIGGEST_KEPT:
            return
        with self._lock:
            self._kept[question] = (time.monotonic(), rows)
            self._kept.move_to_end(question)
            while len(self._kept) > self.size:
                self._kept.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._kept.clear()


ANSWERS = Answers()


def _fetch(sql: str) -> list[tuple[Any, ...]]:
    """In a transaction of its own: only there does ``read_only`` hold, and the database refuses a write."""
    with _pool().connection() as connection, connection.transaction():
        return connection.execute(sql).fetchall()


def again_after_a_change[T](action: Callable[[], T]) -> T:
    """Aurora DSQL refuses the first statement on a line that has not yet seen a new table (error 40001).
    The same statement works on the next try. ``action`` must be one transaction."""
    import psycopg
    for _ in range(TRIES - 1):
        try:
            return action()
        except psycopg.errors.SerializationFailure:
            time.sleep(0.05)
    return action()


def _plain(value: Any) -> Any:
    """The app works with int and float, as SQLite gives them: 1 for true, no exact decimals."""
    if isinstance(value, bool):
        return int(value)
    if not isinstance(value, Decimal):
        return value
    whole = value.is_finite() and value.as_tuple().exponent == 0
    return int(value) if whole else float(value)


class Pool:
    """Open connections, kept for the next question. A new one costs a sign-in; an old one is closed."""

    def __init__(self, url: str) -> None:
        self.url = url
        self._idle: list[tuple[Any, float]] = []
        self._lock = threading.Lock()

    @contextmanager
    def connection(self) -> Iterator[Any]:
        """A read-only connection. One that failed is closed, never used again."""
        connection, opened_at = self._take() or (connect(self.url), time.monotonic())
        try:
            yield connection
        except BaseException:
            connection.close()
            raise
        with self._lock:
            if len(self._idle) < KEEP_IDLE:
                self._idle.append((connection, opened_at))
                return
        connection.close()

    def _take(self) -> tuple[Any, float] | None:
        while True:
            with self._lock:
                if not self._idle:
                    return None
                connection, opened_at = self._idle.pop()
            if time.monotonic() - opened_at < KEEP_SECONDS and _alive(connection):
                return connection, opened_at
            connection.close()


def _alive(connection: Any) -> bool:
    """A Lambda may sleep between two questions, and the line may be gone when it wakes."""
    import psycopg
    try:
        connection.execute("SELECT 1")
    except psycopg.Error:
        return False
    return True


def connect(url: str, *, read_only: bool = True) -> Any:
    """One connection. One that does not open in time is tried again: nothing has happened on it yet."""
    import psycopg
    for _ in range(OPEN_TRIES - 1):
        try:
            return _open(url, read_only)
        except psycopg.errors.ConnectionTimeout:
            log.warning("the sales warehouse did not open a connection in %s s; trying again", OPEN_SECONDS)
    return _open(url, read_only)


def _open(url: str, read_only: bool) -> Any:
    """For ``dsql://`` the password is a token that AWS signs for this program's role."""
    import psycopg
    address = urlsplit(url)
    if address.scheme == "dsql":
        import certifi  # the public roots; a Lambda has no store libpq knows
        connection = psycopg.connect(host=address.hostname, user=address.username, dbname="postgres",
                                     password=_token(address.hostname or "", address.username or ""),
                                     sslmode="verify-full", sslrootcert=certifi.where(),
                                     connect_timeout=OPEN_SECONDS, autocommit=True)
    else:
        connection = psycopg.connect(url, autocommit=True, connect_timeout=OPEN_SECONDS)
    connection.read_only = read_only
    connection.prepare_threshold = None         # each question is new: nothing to prepare
    return connection


def _token(endpoint: str, role: str) -> str:
    """A sign-in token for one connection. ``admin`` is the loader; every other role only reads."""
    import boto3
    region = endpoint.split(".")[2]             # <id>.dsql.<region>.on.aws
    client = boto3.client("dsql", region_name=region)
    if role == "admin":
        return client.generate_db_connect_admin_auth_token(endpoint, region)
    return client.generate_db_connect_auth_token(endpoint, region)


_POOLS: dict[str, Pool] = {}
_POOLS_LOCK = threading.Lock()


def _pool() -> Pool:
    url = os.environ.get("SALES_WAREHOUSE_URL")
    if not url:
        raise WarehouseUnavailable("this file holds only names, and SALES_WAREHOUSE_URL is not set")
    with _POOLS_LOCK:
        if url not in _POOLS:
            _POOLS[url] = Pool(url)
        return _POOLS[url]
