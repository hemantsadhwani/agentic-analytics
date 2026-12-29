"""Rate limits: one contract for the memory, DynamoDB and Redis limiters.

DynamoDB runs against ``FakeDynamo`` below (a few lines, in memory) and, only when
``TEST_DYNAMODB_TABLE`` is set, against a real table. Redis runs against ``fakeredis`` (an
in-process fake) and, only when ``TEST_REDIS_URL`` is set, against a real server too. Every
test uses a fresh owner, so a real table's or server's other keys are never touched.
"""

from __future__ import annotations

import os
import threading
import uuid

import pytest

from agentic_reporting.core.ratelimit import (
    DynamoRateLimiter,
    MemoryRateLimiter,
    RedisRateLimiter,
    open_limiter,
)


class Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class FakeDynamo:
    """Just enough of the DynamoDB client for ``DynamoRateLimiter``: ``update_item`` with
    ``ADD`` and ``SET``, atomic (a lock stands in for DynamoDB's per-item atomicity)."""

    def __init__(self) -> None:
        self.items: dict[tuple[str, str], dict[str, dict[str, str]]] = {}
        self._lock = threading.Lock()

    def update_item(self, **kw):
        assert kw["UpdateExpression"] == "ADD #c :one SET #e = :end"
        names, values = kw["ExpressionAttributeNames"], kw["ExpressionAttributeValues"]
        key = (kw["Key"]["pk"]["S"], kw["Key"]["sk"]["S"])
        with self._lock:
            item = self.items.setdefault(key, {"pk": kw["Key"]["pk"], "sk": kw["Key"]["sk"]})
            old = int(item.get(names["#c"], {"N": "0"})["N"])
            item[names["#c"]] = {"N": str(old + int(values[":one"]["N"]))}
            item[names["#e"]] = values[":end"]
            assert kw["ReturnValues"] == "UPDATED_NEW"
            return {"Attributes": {names["#c"]: item[names["#c"]], names["#e"]: item[names["#e"]]}}


@pytest.fixture
def clock() -> Clock:
    return Clock(1_800_000_000.0)          # a multiple of 60: a window starts here


@pytest.fixture
def owner() -> str:
    return f"u:tester-{uuid.uuid4().hex[:8]}"


@pytest.fixture(params=["memory", "fakedynamo", "dynamodb", "fakeredis", "redis"])
def limiter(request, clock):
    if request.param == "memory":
        return MemoryRateLimiter(clock=clock)
    if request.param == "fakedynamo":
        return DynamoRateLimiter("state", client=FakeDynamo(), clock=clock)
    if request.param == "dynamodb":
        table = os.environ.get("TEST_DYNAMODB_TABLE")
        if not table:
            pytest.skip("TEST_DYNAMODB_TABLE not set: no DynamoDB table to test against")
        pytest.importorskip("boto3")
        return DynamoRateLimiter(table, clock=clock)
    if request.param == "fakeredis":
        fakeredis = pytest.importorskip("fakeredis", reason="fakeredis not installed (pip install '.[dev]')")
        return RedisRateLimiter(fakeredis.FakeRedis(), clock=clock)
    url = os.environ.get("TEST_REDIS_URL")
    if not url:
        pytest.skip("TEST_REDIS_URL not set: no Redis server to test against")
    redis = pytest.importorskip("redis", reason="redis not installed (pip install -e '.[redis]')")
    return RedisRateLimiter(redis.Redis.from_url(url), clock=clock)


def test_fixed_window(limiter, clock, owner):
    results = [limiter.allow(owner, "chat_question", 3, 60) for _ in range(5)]
    assert [ok for ok, _ in results] == [True, True, True, False, False]
    assert all(wait == 60 for _, wait in results)
    clock.now += 45.5
    assert limiter.allow(owner, "chat_question", 3, 60) == (False, 15)      # ceil(14.5)
    clock.now += 14.5                                                       # a new window
    assert limiter.allow(owner, "chat_question", 3, 60) == (True, 60)


def test_owners_and_names_are_separate(limiter, owner):
    other = owner.replace("tester", "other")
    assert limiter.allow(owner, "chat_question", 1, 60)[0] is True
    assert limiter.allow(owner, "chat_question", 1, 60)[0] is False
    assert limiter.allow(other, "chat_question", 1, 60)[0] is True          # another owner
    assert limiter.allow(owner, "report_run", 1, 60)[0] is True             # another name


def test_limit_zero_refuses(limiter, owner):
    assert limiter.allow(owner, "x", 0, 10) == (False, 10)


def test_bad_arguments_refused(limiter, owner):
    for args in (("alice", "x", 1, 1), (owner, "Bad-Name", 1, 1), (owner, "x", -1, 1),
                 (owner, "x", 1, 0), (owner, "x", 1.5, 1), (owner, "x", 1, 2.0)):
        with pytest.raises(ValueError):
            limiter.allow(*args)


def test_threads_never_overshoot(limiter, owner):
    allowed: list[bool] = []

    def worker():
        for _ in range(20):
            allowed.append(limiter.allow(owner, "burst", 50, 60)[0])

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(allowed) == 50 and len(allowed) == 160


def test_redis_key_expires_once(clock, owner):
    """The window's key gets a TTL on the first hit; later hits do not push it back."""
    fakeredis = pytest.importorskip("fakeredis")
    r = fakeredis.FakeRedis()
    lim = RedisRateLimiter(r, clock=clock)
    lim.allow(owner, "q", 5, 60)
    key = f"rl:{owner}:q:{int(clock.now)}"
    assert 0 < r.ttl(key) <= 60
    r.expire(key, 5)                      # pretend 55 seconds passed on the server
    lim.allow(owner, "q", 5, 60)
    assert r.ttl(key) <= 5                # NX: the second hit did not reset it to 60
    assert int(r.get(key)) == 2


def test_dynamo_limiters_share_one_count(clock, owner):
    """The point of DynamoDB: two copies of the app (two Lambdas) count together."""
    table = FakeDynamo()
    one = DynamoRateLimiter("state", client=table, clock=clock)
    two = DynamoRateLimiter("state", client=table, clock=clock)
    assert one.allow(owner, "chat", 3, 60)[0] and two.allow(owner, "chat", 3, 60)[0]
    assert one.allow(owner, "chat", 3, 60)[0] is True
    assert two.allow(owner, "chat", 3, 60)[0] is False                     # the 4th, across both
    assert len(table.items) == 1
    clock.now += 60                                                          # a new window
    assert two.allow(owner, "chat", 3, 60) == (True, 60)


def test_dynamo_item_is_keyed_like_the_store_and_expires(clock, owner):
    """pk = owner, sk = rate_limit#<name>.<window start>, TTL ``expires`` = the window's end."""
    table = FakeDynamo()
    lim = DynamoRateLimiter("state", client=table, clock=clock)
    clock.now += 7
    lim.allow(owner, "chat", 5, 60)
    lim.allow(owner, "chat", 5, 60)
    start = 1_800_000_000
    item = table.items[(owner, f"rate_limit#chat.{start}")]
    assert item["c_count"] == {"N": "2"}
    assert item["expires"] == {"N": str(start + 60)}


def test_dynamo_counter_lives_beside_the_state_store(monkeypatch, clock, owner):
    """Against moto (a fake of the real API): the update is valid, and the state store reads
    the counter as one of its own counter items, so both share one table without clashing."""
    moto = pytest.importorskip("moto", reason="moto not installed (pip install -e '.[dev]')")
    for var in ("AWS_PROFILE", "AWS_SESSION_TOKEN", "AWS_SECURITY_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        import boto3

        from agentic_reporting.core.store.dynamodb import DynamoStore, table_definition
        boto3.client("dynamodb").create_table(**table_definition("state"))
        store = DynamoStore("state", clock=clock)
        store.put(owner, "chat", "1800000000", {"note": "a store item"})    # a look-alike key
        lim = open_limiter("dynamodb://state")
        lim.clock = clock
        assert [lim.allow(owner, "chat", 1, 60)[0] for _ in range(2)] == [True, False]
        assert store.get(owner, "rate_limit", "chat.1800000000") == {"count": 2.0}
        assert store.get(owner, "chat", "1800000000") == {"note": "a store item"}


def test_memory_forgets_old_windows(clock, owner):
    lim = MemoryRateLimiter(clock=clock)
    for i in range(10):
        lim.allow(owner, f"n{i}", 1, 60)
    clock.now += 120
    lim.allow(owner, "n0", 1, 60)
    assert len(lim._counts) == 1


def test_open_limiter(monkeypatch):
    monkeypatch.delenv("RATE_LIMIT", raising=False)
    assert isinstance(open_limiter(), MemoryRateLimiter)
    assert isinstance(open_limiter("memory://"), MemoryRateLimiter)
    pytest.importorskip("redis")
    r = open_limiter("redis://localhost:6399/0")          # no connection is made until used
    assert isinstance(r, RedisRateLimiter)
    monkeypatch.setenv("RATE_LIMIT", "redis://localhost:6399/1")
    assert isinstance(open_limiter(), RedisRateLimiter)
    monkeypatch.setenv("RATE_LIMIT", "dynamodb://aref-dev-state")
    d = open_limiter()                                    # no AWS call until first use
    assert isinstance(d, DynamoRateLimiter) and d.table == "aref-dev-state"
    assert open_limiter("dynamodb://t").table == "t"
    for bad in ("dynamodb://", "sqlite:///x", "rediss"):
        with pytest.raises(ValueError, match="unknown rate limit URL"):
            open_limiter(bad)
