"""Rate limits: "at most N of these per owner per window". Memory, DynamoDB or Redis (ADR-0020).

    from agentic_reporting.core.ratelimit import open_limiter
    limiter = open_limiter()                       # $RATE_LIMIT, else in memory
    ok, wait_s = limiter.allow("u:asha", "chat_question", limit=20, window_s=60)

| ``RATE_LIMIT``          | class                | where the count lives            | used by          |
|-------------------------|----------------------|----------------------------------|------------------|
| ``memory://`` (default) | ``MemoryRateLimiter``| this process only                | dev, tests       |
| ``dynamodb://<table>``  | ``DynamoRateLimiter``| the state table, shared by all   | AWS (chat Lambda)|
| ``redis://...``         | ``RedisRateLimiter`` | a Redis server, shared by all    | optional adapter |

A **fixed window**: time is cut into windows of ``window_s`` seconds (12:00:00-12:00:59,
12:01:00-...). Each call counts one, and is allowed while the window's count is at most
``limit``. Refused calls count too, so hammering does not help. ``wait_s`` is the number of
seconds until the window ends. Known edge: up to ``2 x limit`` calls can pass in a short
burst that straddles two windows. A sliding window fixes that, at more cost; not needed yet.

Each window has its own counter, and the counter carries an expiry, so old counters delete
themselves (Redis ``EXPIRE``, DynamoDB TTL).
"""

from __future__ import annotations

import math
import os
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

from agentic_reporting.core.store.base import check_names
from agentic_reporting.core.store.dynamodb import TTL_ATTRIBUTE


class RateLimiter(Protocol):
    def allow(self, owner: str, name: str, limit: int, window_s: int) -> tuple[bool, int]: ...


def _check(owner: str, name: str, limit: int, window_s: int) -> None:
    check_names(owner, name)            # same owner and name rules as the state stores
    if not isinstance(limit, int) or limit < 0:
        raise ValueError(f"limit must be an int >= 0, got {limit!r}")
    if not isinstance(window_s, int) or window_s < 1:
        raise ValueError(f"window_s must be an int >= 1, got {window_s!r}")


def _window(now: float, window_s: int) -> tuple[int, int]:
    """(start of the current window, whole seconds until it ends; at least 1)."""
    start = int(now // window_s) * window_s
    return start, max(1, math.ceil(start + window_s - now))


class MemoryRateLimiter:
    """One process only: two copies of the app would each allow ``limit``. For dev and tests."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self.clock = clock
        # (owner, name, window start) -> [count, when the counter may be forgotten]
        self._counts: dict[tuple[str, str, int], list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, owner: str, name: str, limit: int, window_s: int) -> tuple[bool, int]:
        _check(owner, name, limit, window_s)
        now = self.clock()
        start, wait = _window(now, window_s)
        with self._lock:
            # Forget counters whose window has ended, so memory does not grow forever.
            for k in [k for k, v in self._counts.items() if v[1] <= now]:
                del self._counts[k]
            # Same key as Redis: one name should always be used with one window length.
            entry = self._counts.setdefault((owner, name, start), [0, start + window_s])
            entry[0] += 1
            return entry[0] <= limit, wait


class RedisRateLimiter:
    """Shared by every copy of the app. Key ``rl:{owner}:{name}:{window_start}``.

    An optional adapter: tested (``fakeredis``, and a real server in CI), not deployed. On AWS
    the count lives in DynamoDB (``DynamoRateLimiter``), so there is no Redis to run.

    ``INCR`` and ``EXPIRE ... NX`` go in one ``MULTI``/``EXEC`` transaction, so they run
    together with nothing in between. ``NX`` sets the expiry only when the key has none, that
    is on the first increment; later increments do not push it back. A Lua script would also
    work, but it is one more language to read, and ``fakeredis`` needs an extra package to run
    it. ``EXPIRE NX`` needs Redis 7.0 or newer.
    """

    def __init__(self, client: Any, clock: Callable[[], float] = time.time) -> None:
        self.client = client
        self.clock = clock

    def allow(self, owner: str, name: str, limit: int, window_s: int) -> tuple[bool, int]:
        _check(owner, name, limit, window_s)
        start, wait = _window(self.clock(), window_s)
        key = f"rl:{owner}:{name}:{start}"
        pipe = self.client.pipeline(transaction=True)
        pipe.incr(key)
        pipe.expire(key, window_s, nx=True)
        count, _ = pipe.execute()
        return int(count) <= limit, wait


class DynamoRateLimiter:
    """Shared by every copy of the app, through the state table. No extra server.

    One item per owner, name and window, keyed like any state-store item (ADR-0020):

    ======  ==================================  =========================================
    pk      ``u:asha``                          the owner, as in the state store
    sk      ``rate_limit#chat.1800000000``      kind ``rate_limit``, key ``<name>.<window start>``
    c_count ``3``                               the count (a store counter, ``c_<name>``)
    expires ``1800000060``                      the window's end: the table's TTL attribute
    ======  ==================================  =========================================

    One ``UpdateItem`` does ``ADD c_count 1`` and sets ``expires``. DynamoDB runs one update
    on one item atomically, so two Lambda copies never lose a count. ``ReturnValues=
    UPDATED_NEW`` hands back the new count in the same call: one write per question, no read.
    TTL deletes the item some time after ``expires`` (it can take days); the window start is
    in the key, so an old item is never read again. Needs ``dynamodb:UpdateItem``.
    """

    KIND = "rate_limit"

    def __init__(self, table: str, client: Any = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.table = table
        self.clock = clock
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:          # made on first use: no network call until then
            import boto3
            self._client = boto3.client("dynamodb")
        return self._client

    def allow(self, owner: str, name: str, limit: int, window_s: int) -> tuple[bool, int]:
        _check(owner, name, limit, window_s)
        start, wait = _window(self.clock(), window_s)
        out = self.client.update_item(
            TableName=self.table,
            Key={"pk": {"S": owner}, "sk": {"S": f"{self.KIND}#{name}.{start}"}},
            UpdateExpression="ADD #c :one SET #e = :end",
            ExpressionAttributeNames={"#c": "c_count", "#e": TTL_ATTRIBUTE},
            ExpressionAttributeValues={":one": {"N": "1"}, ":end": {"N": str(start + window_s)}},
            ReturnValues="UPDATED_NEW")
        count = int(out["Attributes"]["c_count"]["N"])
        return count <= limit, wait


def open_limiter(url: str | None = None) -> RateLimiter:
    """Open ``url``, else ``$RATE_LIMIT``, else an in-memory limiter."""
    url = url or os.environ.get("RATE_LIMIT") or "memory://"
    if url == "memory://":
        return MemoryRateLimiter()
    if url.startswith("dynamodb://") and len(url) > len("dynamodb://"):
        return DynamoRateLimiter(url[len("dynamodb://"):])
    if url.startswith(("redis://", "rediss://")):
        import redis
        return RedisRateLimiter(redis.Redis.from_url(url))
    raise ValueError(f"unknown rate limit URL {url!r}: use memory://, dynamodb://<table> or redis://...")
