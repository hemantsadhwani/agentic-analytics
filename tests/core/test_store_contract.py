"""One contract, every state back end (ADR-0020): memory, SQLite, DynamoDB (moto), Postgres.

The same tests run against each store, so "the stores behave the same" is a tested claim.

* memory and SQLite always run.
* DynamoDB runs against ``moto``, an in-process fake of AWS: no network, fake credentials.
  It skips if moto is not installed.
* Postgres runs only when ``TEST_POSTGRES_URL`` names a throwaway database with pgvector
  (CI sets one up). Every test uses fresh random owners, so it never touches other rows.
"""

from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from agentic_reporting.core.store import ORG, AddOptions, PutOptions, open_store
from agentic_reporting.core.store.base import check_names
from agentic_reporting.core.store.memory import MemoryStore
from agentic_reporting.core.store.sqlite import SqliteStore

BACKENDS = ["memory", "sqlite", "dynamodb", "postgres"]


class Clock:
    """A clock the test moves by hand, so expiry needs no sleeping."""

    def __init__(self, now: float = 1_800_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def owners() -> tuple[str, str]:
    """Two fresh users per test: Postgres and moto state never leaks between tests."""
    tag = uuid.uuid4().hex[:8]
    return f"u:alice-{tag}", f"u:bob-{tag}"


@pytest.fixture
def dynamo_env(monkeypatch):
    """Fake credentials and region, and moto's mock on: a real AWS call is impossible."""
    moto = pytest.importorskip("moto", reason="moto not installed (pip install -e '.[dev]')")
    for var in ("AWS_PROFILE", "AWS_SESSION_TOKEN", "AWS_SECURITY_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        yield


@pytest.fixture(params=BACKENDS)
def store(request, tmp_path, clock):
    name = request.param
    if name == "memory":
        yield MemoryStore(clock=clock)
    elif name == "sqlite":
        yield SqliteStore(tmp_path / "state.sqlite", clock=clock)
    elif name == "dynamodb" and os.environ.get("TEST_DYNAMODB_TABLE"):
        # A real table, made and deleted by whoever runs this (docs/runbooks). Each test uses
        # fresh owners, so tests do not see each other's items.
        from agentic_reporting.core.store.dynamodb import DynamoStore
        yield DynamoStore(os.environ["TEST_DYNAMODB_TABLE"], clock=clock)
    elif name == "dynamodb":
        request.getfixturevalue("dynamo_env")
        import boto3

        from agentic_reporting.core.store.dynamodb import TTL_ATTRIBUTE, DynamoStore, table_definition
        client = boto3.client("dynamodb", region_name="us-east-1")
        client.create_table(**table_definition("state"))
        client.update_time_to_live(TableName="state", TimeToLiveSpecification={
            "Enabled": True, "AttributeName": TTL_ATTRIBUTE})
        yield DynamoStore("state", client=client, clock=clock)
    else:
        url = os.environ.get("TEST_POSTGRES_URL")
        if not url:
            pytest.skip("TEST_POSTGRES_URL not set: no Postgres server to test against")
        pytest.importorskip("psycopg", reason="psycopg not installed (pip install -e '.[postgres]')")
        from agentic_reporting.core.store.postgres import PostgresStore
        s = PostgresStore(url, clock=clock)
        s.setup()
        yield s


# --- isolation: the owner is the partition ------------------------------------------------

def test_owners_are_isolated(store, owners):
    a, b = owners
    store.put(a, "note", "k1", {"who": "a", "embedding": [1.0, 0.0]})
    store.put(b, "note", "k1", {"who": "b", "embedding": [1.0, 0.0]})
    assert store.get(a, "note", "k1") == {"who": "a", "embedding": [1.0, 0.0]}
    assert store.get(b, "note", "k1") == {"who": "b", "embedding": [1.0, 0.0]}
    assert [body["who"] for _, body in store.query(a, "note")] == ["a"]
    assert [body["who"] for _, body, _ in store.nearest(b, "note", [1.0, 0.0])] == ["b"]

    store.add(a, "budget", "day", {"calls": 5})
    store.add(b, "budget", "day", {"calls": 1})
    assert store.get(a, "budget", "day") == {"calls": 5.0}
    assert store.add(b, "budget", "day", {"calls": 1}, AddOptions(limits={"calls": 3})) == {"calls": 2.0}

    assert store.delete(b, "note", "k1") is True
    assert store.get(b, "note", "k1") is None
    assert store.get(a, "note", "k1") == {"who": "a", "embedding": [1.0, 0.0]}   # A untouched
    assert store.delete(b, "note", "k1") is False


def test_org_is_its_own_owner(store, owners):
    a, _ = owners
    key = f"run-{uuid.uuid4().hex[:8]}"
    store.put(ORG, "report_run", key, {"shared": True})
    assert store.get(a, "report_run", key) is None
    assert store.get(ORG, "report_run", key) == {"shared": True}
    assert store.delete(ORG, "report_run", key) is True


# --- documents ----------------------------------------------------------------------------

def test_body_round_trips_exactly(store, owners):
    a, _ = owners
    body = {"f": 0.1, "tiny": 1.5e-7, "huge": 1e300, "neg": -2.5, "i": 42, "big": 2**53 + 1,
            "none": None, "t": True, "s": "naïve ₹ 漢字 \"quoted\"", "empty": {},
            "nested": {"l": [1, 2.25, [3, {"x": None}]], "d": {"e": []}}}
    assert store.put(a, "doc", "k", body) is True
    got = store.get(a, "doc", "k")
    assert got == body
    assert isinstance(got["f"], float) and isinstance(got["i"], int) and isinstance(got["huge"], float)


def test_put_overwrites_and_get_missing(store, owners):
    a, _ = owners
    assert store.get(a, "doc", "nope") is None
    store.put(a, "doc", "k", {"v": 1})
    assert store.put(a, "doc", "k", {"v": 2}) is True
    assert store.get(a, "doc", "k") == {"v": 2}


def test_a_rising_number_never_goes_back(store, owners, clock):
    """``rising``: a write that comes late, with the same or a lower number, changes nothing."""
    a, _ = owners

    def put(number, expires=None):
        return store.put(a, "doc", "r", {"rank": number, "v": f"n{number}"},
                         PutOptions(rising="rank", expires_at=expires))
    assert put(10) is True and put(11) is True
    assert put(11) is False and put(9) is False
    assert store.get(a, "doc", "r") == {"rank": 11, "v": "n11"}
    assert put(12, int(clock.now) + 5) is True
    clock.now += 6
    assert put(1) is True                                    # an expired item is no item
    store.put(a, "doc", "plain", {"v": 1})
    assert store.put(a, "doc", "plain", {"rank": 1}, PutOptions(rising="rank")) is True


def test_a_rising_write_looks_at_the_number_that_is_there_however_it_was_written(store, owners):
    """A plain ``put`` in between changes nothing about the rule: every store compares the live body."""
    a, _ = owners

    def rise(number):
        return store.put(a, "doc", "r", {"rank": number, "v": "rising"}, PutOptions(rising="rank"))
    assert store.put(a, "doc", "r", {"rank": 5, "v": "plain"}) is True
    assert rise(3) is False and rise(5) is False
    assert store.get(a, "doc", "r") == {"rank": 5, "v": "plain"}
    assert rise(6) is True
    assert store.put(a, "doc", "r", {"rank": 2, "v": "plain"}) is True      # a plain put may lower it
    assert rise(2) is False and rise(3) is True
    assert store.get(a, "doc", "r") == {"rank": 3, "v": "rising"}


def test_many_rising_writers_leave_the_highest_after_a_plain_put(store, owners):
    a, _ = owners
    store.put(a, "doc", "r", {"rank": 7})
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda n: store.put(a, "doc", "r", {"rank": n}, PutOptions(rising="rank")),
                      [3, 17, 5, 40, 2, 39, 11, 40, 1, 8]))
    assert store.get(a, "doc", "r") == {"rank": 40}


def test_many_rising_writers_leave_the_highest(store, owners):
    a, _ = owners
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda n: store.put(a, "doc", "r", {"rank": n}, PutOptions(rising="rank")),
                      [3, 17, 5, 40, 2, 39, 11, 40, 1, 8]))
    assert store.get(a, "doc", "r") == {"rank": 40}


@pytest.mark.parametrize("body", [{}, {"rank": "3"}, {"rank": True}, {"rank": float(2)}])
def test_a_rising_write_needs_a_whole_number(store, owners, body):
    with pytest.raises(ValueError, match="rising"):
        store.put(owners[0], "doc", "r", body, PutOptions(rising="rank"))


def test_create_only_never_overwrites(store, owners):
    a, _ = owners
    assert store.put(a, "doc", "k", {"v": 1}, PutOptions(create_only=True)) is True
    assert store.put(a, "doc", "k", {"v": 2}, PutOptions(create_only=True)) is False
    assert store.get(a, "doc", "k") == {"v": 1}


def test_body_must_be_json(store, owners):
    a, _ = owners
    for bad in ({"x": float("nan")}, {"x": {1, 2}}, {1: "int key"}, ["not", "a", "dict"]):
        with pytest.raises(ValueError):
            store.put(a, "doc", "k", bad)
    assert store.get(a, "doc", "k") is None


# --- query --------------------------------------------------------------------------------

def test_query_orders_by_key_and_limits(store, owners):
    a, _ = owners
    for k in ["2026-12-03", "2026-12-01", "2026-12-02", "B", "a"]:
        store.put(a, "turn", k, {"k": k})
    store.put(a, "other_kind", "2026-12-09", {"k": "x"})
    keys = [k for k, _ in store.query(a, "turn", newest_first=False)]
    assert keys == ["2026-12-01", "2026-12-02", "2026-12-03", "B", "a"]     # byte order: 'B' < 'a'
    assert [k for k, _ in store.query(a, "turn")] == keys[::-1]
    assert [k for k, _ in store.query(a, "turn", limit=2)] == ["a", "B"]
    assert store.query(a, "turn", limit=1)[0] == ("a", {"k": "a"})
    with pytest.raises(ValueError):
        store.query(a, "turn", limit=0)


def test_query_limit_is_capped_at_200(store, owners):
    a, _ = owners
    for i in range(205):
        store.put(a, "row", f"{i:04d}", {"i": i})
    got = store.query(a, "row", limit=1000)
    assert len(got) == 200 and got[0][0] == "0204"


# --- expiry -------------------------------------------------------------------------------

def test_expired_items_are_gone(store, owners, clock):
    a, _ = owners
    t = int(clock.now)
    store.put(a, "doc", "short", {"v": 1, "embedding": [1.0]}, PutOptions(expires_at=t + 60))
    store.put(a, "doc", "long", {"v": 2, "embedding": [1.0]}, PutOptions(expires_at=t + 3600))
    store.put(a, "doc", "never", {"v": 3, "embedding": [1.0]})
    assert len(store.query(a, "doc")) == 3
    clock.now = t + 60                                  # expires_at itself is already expired
    assert store.get(a, "doc", "short") is None
    assert [k for k, _ in store.query(a, "doc")] == ["never", "long"]
    assert sorted(k for k, _, _ in store.nearest(a, "doc", [1.0], k=5)) == ["long", "never"]
    assert store.delete(a, "doc", "short") is False     # it was already gone
    assert store.put(a, "doc", "long", {"v": 9}, PutOptions(create_only=True)) is False
    clock.now = t + 3600
    assert store.put(a, "doc", "long", {"v": 9}, PutOptions(create_only=True)) is True   # expired: free again
    assert store.get(a, "doc", "long") == {"v": 9}


# --- counters -----------------------------------------------------------------------------

def test_add_creates_and_accumulates(store, owners):
    a, _ = owners
    assert store.add(a, "budget", "d1", {"calls": 1, "usd": 0.25}) == {"calls": 1.0, "usd": 0.25}
    assert store.add(a, "budget", "d1", {"usd": 0.5}) == {"calls": 1.0, "usd": 0.75}
    assert store.get(a, "budget", "d1") == {"calls": 1.0, "usd": 0.75}


def test_add_with_limits_refuses_and_changes_nothing(store, owners):
    a, _ = owners
    lim = {"calls": 2, "usd": 1.0}
    assert store.add(a, "budget", "d", {"calls": 1}, AddOptions(limits=lim)) == {"calls": 1.0}
    assert store.add(a, "budget", "d", {"calls": 1}, AddOptions(limits=lim)) == {"calls": 2.0}
    assert store.add(a, "budget", "d", {"calls": 1}, AddOptions(limits=lim)) is None        # calls at cap
    assert store.get(a, "budget", "d") == {"calls": 2.0}
    # A limit on a counter the add does not touch: spend 1.0 blocks further calls.
    assert store.add(a, "budget", "e", {"usd": 1.0}) == {"usd": 1.0}
    assert store.add(a, "budget", "e", {"calls": 1}, AddOptions(limits=lim)) is None
    assert store.get(a, "budget", "e") == {"usd": 1.0}
    # A limit of 0 refuses even a new item, and creates nothing.
    assert store.add(a, "budget", "z", {"calls": 1}, AddOptions(limits={"calls": 0})) is None
    assert store.get(a, "budget", "z") is None


def test_add_expiry_starts_counting_again(store, owners, clock):
    a, _ = owners
    t = int(clock.now)
    store.add(a, "budget", "w", {"calls": 3}, AddOptions(expires_at=t + 10))
    assert store.add(a, "budget", "w", {"calls": 1}) == {"calls": 4.0}          # expiry kept
    clock.now = t + 10
    assert store.get(a, "budget", "w") is None
    assert store.add(a, "budget", "w", {"calls": 1}, AddOptions(limits={"calls": 2})) == {"calls": 1.0}


def test_add_on_a_document_is_refused(store, owners):
    a, _ = owners
    store.put(a, "doc", "k", {"text": "hello"})
    with pytest.raises(ValueError):
        store.add(a, "doc", "k", {"n": 1})
    assert store.get(a, "doc", "k") == {"text": "hello"}


def test_add_bad_amounts_refused(store, owners):
    a, _ = owners
    for amounts, limits in (({}, None), ({"Bad-Name": 1}, None), ({"n": float("inf")}, None),
                            ({"n": "1"}, None), ({"n": True}, None), ({"n": 1}, {"n": "2"})):
        with pytest.raises(ValueError):
            store.add(a, "budget", "k", amounts, AddOptions(limits=limits))


def test_add_is_atomic_under_threads(store, owners):
    """8 threads x 25 adds of 1 with limit 50: exactly 50 succeed, the counter ends at 50."""
    from agentic_reporting.core.store.dynamodb import DynamoStore
    if isinstance(store, DynamoStore) and not os.environ.get("TEST_DYNAMODB_TABLE"):
        # Tried: moto lets 51 or more through, because moto does not serialise concurrent
        # conditional writes. Real DynamoDB does (one conditional UpdateItem is atomic): this
        # test runs against a real table when TEST_DYNAMODB_TABLE is set.
        pytest.skip("moto does not serialise concurrent conditional writes; set TEST_DYNAMODB_TABLE")
    a, _ = owners

    def worker() -> int:
        """Adds that got through, of 25 tries."""
        return sum(store.add(a, "budget", "hammer", {"n": 1}, AddOptions(limits={"n": 50})) is not None
                   for _ in range(25))

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(worker) for _ in range(8)]
    # result() raises a worker's error here, in the test's own thread
    assert sum(future.result() for future in futures) == 50
    assert store.get(a, "budget", "hammer") == {"n": 50.0}


# --- nearest ------------------------------------------------------------------------------

def test_nearest_orders_by_cosine(store, owners):
    a, _ = owners
    store.put(a, "chunk", "east", {"embedding": [1.0, 0.0, 0.0]})
    store.put(a, "chunk", "north_east", {"embedding": [1.0, 1.0, 0.0]})
    store.put(a, "chunk", "north", {"embedding": [0.0, 2.0, 0.0]})
    store.put(a, "chunk", "west", {"embedding": [-1.0, 0.0, 0.0]})
    store.put(a, "chunk", "no_vector", {"text": "skipped"})
    store.put(a, "chunk", "short_vector", {"embedding": [1.0, 0.0]})            # other length
    store.put(a, "chunk", "zero", {"embedding": [0.0, 0.0, 0.0]})
    hits = store.nearest(a, "chunk", [2.0, 0.1, 0.0], k=3)
    assert [k for k, _, _ in hits] == ["east", "north_east", "north"]
    assert hits[0][2] == pytest.approx(0.99875, abs=1e-4)
    assert hits[1][1] == {"embedding": [1.0, 1.0, 0.0]}
    all_hits = store.nearest(a, "chunk", [2.0, 0.1, 0.0], k=10)
    assert [k for k, _, _ in all_hits] == ["east", "north_east", "north", "west"]
    assert all_hits[-1][2] == pytest.approx(-0.99875, abs=1e-4)
    assert store.nearest(a, "chunk", [0.0, 0.0, 0.0]) == []
    with pytest.raises(ValueError):
        store.nearest(a, "chunk", [])
    with pytest.raises(ValueError):
        store.nearest(a, "chunk", [1.0], k=0)


# --- names --------------------------------------------------------------------------------

BAD_OWNERS = ["", "alice", "u:", "u:bad id", "u:a#b", "u:a/b", "u:a:b", "U:alice", "orgs", None]
BAD_KINDS = ["", "Note", "1note", "no-te", "n" * 33, "a#b", None]
BAD_KEYS = ["", "a#b", "line\nbreak", "tab\t", "nul\x00", "k" * 201, None, 7]


def test_bad_names_refused(store, owners):
    a, _ = owners
    for owner in BAD_OWNERS:
        with pytest.raises(ValueError):
            store.put(owner, "doc", "k", {})
        with pytest.raises(ValueError):
            store.query(owner, "doc")
    for kind in BAD_KINDS:
        with pytest.raises(ValueError):
            store.get(a, kind, "k")
        with pytest.raises(ValueError):
            store.nearest(a, kind, [1.0])
    for key in BAD_KEYS:
        with pytest.raises(ValueError):
            store.put(a, "doc", key, {})
        with pytest.raises(ValueError):
            store.delete(a, "doc", key)
        with pytest.raises(ValueError):
            store.add(a, "doc", key, {"n": 1})
    store.put(a, "doc", "k" * 200, {"ok": True})            # 200 chars is the edge, allowed
    store.put(a, "doc", "ünïcode key / with spaces", {"ok": True})
    assert store.get(a, "doc", "ünïcode key / with spaces") == {"ok": True}


def test_check_names_accepts_the_good_ones():
    check_names("org", "report_run", "2026-12-05T10:00:00Z")
    check_names("u:asha.k@example.com", "a" * 32, "x")


# --- open_store ---------------------------------------------------------------------------

def test_open_store_urls(tmp_path, monkeypatch):
    from agentic_reporting.core.store.dynamodb import DynamoStore
    from agentic_reporting.core.store.postgres import PostgresStore
    monkeypatch.delenv("STATE_STORE", raising=False)
    assert isinstance(open_store("memory://"), MemoryStore)
    s = open_store(f"sqlite:///{(tmp_path / 'x' / 's.sqlite').as_posix()}")
    assert isinstance(s, SqliteStore) and (tmp_path / "x" / "s.sqlite").exists()
    d = open_store("dynamodb://my-table")
    assert isinstance(d, DynamoStore) and d.table == "my-table" and d._client is None   # lazy
    assert isinstance(open_store("postgresql://u@localhost/db"), PostgresStore)
    monkeypatch.setenv("STATE_STORE", "memory://")
    assert isinstance(open_store(), MemoryStore)
    for bad in ("redis://x", "sqlite:///", "dynamodb://", "mysql://x"):
        with pytest.raises(ValueError, match="unknown state store URL"):
            open_store(bad)


def test_default_store_is_local_sqlite(tmp_path, monkeypatch):
    monkeypatch.delenv("STATE_STORE", raising=False)
    monkeypatch.chdir(tmp_path)
    s = open_store()
    assert isinstance(s, SqliteStore)
    assert (tmp_path / ".agentic_reporting" / "state.sqlite").exists()


def test_default_path_imports_no_cloud_library(tmp_path):
    """Opening the default store must not import boto3 or psycopg (fresh interpreter)."""
    import subprocess
    import sys
    code = ("import sys; from agentic_reporting.core.store import open_store; open_store(); "
            "print(sorted(m for m in ('boto3', 'botocore', 'psycopg') if m in sys.modules))")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    env.pop("STATE_STORE", None)
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                         cwd=tmp_path, check=True)
    assert out.stdout.strip() == "[]"


def test_query_reads_on_behind_a_key(store, owners):
    """With ``after`` a caller reads everything, page by page, in both orders, one owner at a time."""
    me, other = owners
    for n in range(7):
        store.put(me, "word", f"k{n}", {"n": n})
    store.put(other, "word", "k9", {"n": 99})
    store.put(me, "zebra", "k9", {"n": 98})
    seen, after = [], None
    while page := store.query(me, "word", newest_first=False, limit=3, after=after):
        seen += [body["n"] for _, body in page]
        after = page[-1][0]
    assert seen == [0, 1, 2, 3, 4, 5, 6]
    assert [k for k, _ in store.query(me, "word", limit=2, after="k5")] == ["k4", "k3"]
    assert store.query(me, "word", newest_first=False, after="k6") == []
