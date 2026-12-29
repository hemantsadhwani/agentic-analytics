"""The demand agent's task store (demand_agent/taskstore.py): the same contract on both tables.

Every test in the first part runs twice: on ``SqliteTable`` (local mode) and on ``DynamoTable``
against moto's in-process DynamoDB (the cloud's table: pk/sk strings, ``ttl``, transactions).
So the rules the design leans on are proved on the table the cloud uses, not only on the
stand-in: all-or-nothing opening, forward-only states, a refused write when someone else
wrote first, a stalled review failed on the next read, every ending freeing its series and
month, and the takeover (a new review over one that waits: one write, or nothing at all).

Two tests need a table that is atomic under real threads: eight signers at the same instant,
and two takeovers of one waiting review at the same instant. moto is not (it checks a condition
and writes in two steps with no lock; CI on Linux saw two winners), so those run on SQLite and,
when ``DEMAND_TEST_TABLE`` names one, on a real DynamoDB table. The writes' conditions
themselves are proved on moto without threads, by
``test_change_writes_only_if_nobody_wrote_since_its_read`` and
``test_a_takeover_of_a_review_another_takeover_just_replaced_is_refused``.

The second part is DynamoDB only: what a transaction clash is, and what the function's IAM
policy must allow (no Scan, no DeleteItem).
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from typing import Any

import pytest

pytest.importorskip("a2a")
boto3 = pytest.importorskip("boto3")
moto = pytest.importorskip("moto")

from a2a.server.cluster.task_store import ConcurrentTaskModificationError  # noqa: E402
from a2a.types import ListTasksRequest, Task, TaskState, TaskStatus  # noqa: E402

from demand_agent import taskstore as ts  # noqa: E402
from demand_agent.taskstore import (  # noqa: E402
    STALE_SECONDS,
    STALLED,
    Claims,
    Conflict,
    DynamoTable,
    ReviewStore,
    SqliteTable,
    message_key,
)
from demand_agent.taskstore.dynamo import CONFLICT_TRIES  # noqa: E402

S = TaskState
TABLE = "aref-test-demand-tasks"
DAY = "2027-01-15"


class Clock:
    def __init__(self) -> None:
        self.t = 1_800_000_000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def dynamo():
    with moto.mock_aws():
        client = boto3.client("dynamodb", region_name="ap-south-1", aws_access_key_id="x",
                              aws_secret_access_key="x")
        client.create_table(
            TableName=TABLE, BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"},
                                  {"AttributeName": "sk", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"},
                       {"AttributeName": "sk", "KeyType": "RANGE"}])
        yield client


@pytest.fixture(params=["sqlite", "dynamodb"])
def store(request, monkeypatch) -> ReviewStore:
    clock = Clock()
    # The tables check ``ttl`` against the wall clock; pin it to the test's clock.
    monkeypatch.setattr(time, "time", clock)
    if request.param == "sqlite":
        return ReviewStore(SqliteTable(":memory:"), clock=clock)
    return ReviewStore(DynamoTable(TABLE, request.getfixturevalue("dynamo")), clock=clock)


def task(tid: str = "t1", state: int = S.TASK_STATE_SUBMITTED, ctx: str = "c1") -> Task:
    return Task(id=tid, context_id=ctx, status=TaskStatus(state=state))


def claims(message: str = "m1", series: str = "total", period: str = "2013-06", cap: int = 40) -> Claims:
    return Claims(message=message_key(message), open=f"{series}#{period}", day=DAY, cap=cap)


def moved(t: Task, state: int) -> Task:
    out = Task()
    out.CopyFrom(t)
    out.status.CopyFrom(TaskStatus(state=state))
    return out


def state_of(store: ReviewStore, tid: str) -> str:
    t = store.load(tid)
    return S.Name(t.status.state) if t else "gone"


# --- opening: all or nothing ----------------------------------------------------------------------

def test_a_stored_task_reads_back_as_it_was_written(store: ReviewStore) -> None:
    t = task()
    t.metadata.update({"requestedBy": "asha", "traceId": "abc"})
    store.create(t, claims())
    assert store.load("t1") == t and store.load("nope") is None


def test_the_same_message_twice_is_refused_and_points_to_the_first_task(store: ReviewStore) -> None:
    store.create(task("t1"), claims("m1", period="2013-06"))
    with pytest.raises(Conflict) as c:
        store.create(task("t2"), claims("m1", period="2013-07"))
    assert (c.value.kind, c.value.task_id) == ("message", "t1")
    assert store.load("t2") is None


def test_one_live_review_per_series_and_month(store: ReviewStore) -> None:
    store.create(task("t1"), claims("m1"))
    with pytest.raises(Conflict) as c:
        store.create(task("t2"), claims("m2"))
    assert (c.value.kind, c.value.task_id) == ("open", "t1")
    store.create(task("t3"), claims("m3", period="2013-07"))     # another month is free


def test_a_refused_opening_writes_nothing_at_all(store: ReviewStore) -> None:
    store.create(task("t1"), claims("m1"))
    with pytest.raises(Conflict):
        store.create(task("t2"), claims("m2"))                   # the month is taken
    # Not the message claim and not a place under the cap either: m2 can still open another month.
    store.create(task("t2"), claims("m2", period="2013-07", cap=2))


def test_the_daily_cap_counts_accepted_reviews_only(store: ReviewStore) -> None:
    store.create(task("t1"), claims("m1", period="2013-06", cap=2))
    store.create(task("t2"), claims("m2", period="2013-07", cap=2))
    with pytest.raises(Conflict) as c:
        store.create(task("t3"), claims("m3", period="2013-08", cap=2))
    assert c.value.kind == "cap" and store.load("t3") is None


def test_a_cap_of_zero_takes_no_review(store: ReviewStore) -> None:
    with pytest.raises(Conflict) as c:
        store.create(task("t1"), claims(cap=0))
    assert c.value.kind == "cap" and store.load("t1") is None


def test_a_task_id_is_never_stored_twice(store: ReviewStore) -> None:
    store.create(task("t1"))
    with pytest.raises(Conflict) as c:
        store.create(task("t1"))
    assert c.value.kind == "exists"


# --- later writes: forward only, and never over someone else's write ------------------------------

def test_states_only_move_forward_and_a_finished_task_is_final(store: ReviewStore) -> None:
    t = task()
    store.create(t, claims())
    assert store.move(moved(t, S.TASK_STATE_WORKING))
    assert store.move(moved(t, S.TASK_STATE_WORKING))            # a progress message: same state
    assert not store.move(moved(t, S.TASK_STATE_SUBMITTED))      # never backwards
    assert store.move(moved(t, S.TASK_STATE_INPUT_REQUIRED))
    assert not store.move(moved(t, S.TASK_STATE_WORKING))
    assert store.move(moved(t, S.TASK_STATE_COMPLETED))
    for late in (S.TASK_STATE_FAILED, S.TASK_STATE_CANCELED, S.TASK_STATE_WORKING):
        assert not store.move(moved(t, late))
    assert state_of(store, "t1") == "TASK_STATE_COMPLETED"


@pytest.mark.parametrize("end", [S.TASK_STATE_COMPLETED, S.TASK_STATE_REJECTED,
                                 S.TASK_STATE_FAILED, S.TASK_STATE_CANCELED])
def test_a_review_that_ends_in_any_of_the_four_ways_frees_its_series_and_month(
        store: ReviewStore, end: int) -> None:
    t = task("t1")
    store.create(t, claims("m1"))
    assert store.move(moved(t, S.TASK_STATE_WORKING))
    assert store.move(moved(t, end))                             # COMPLETED: the agent's own ending
    store.create(task("t2"), claims("m2"))                       # a plain create, no takeover
    assert store.holder("open", "total#2013-06") == "t2"
    assert state_of(store, "t1") == S.Name(end)                  # the finished one is untouched


def test_a_signed_review_frees_its_series_and_month(store: ReviewStore) -> None:
    t = task("t1")
    store.create(t, claims("m1"))
    assert store.move(moved(t, S.TASK_STATE_INPUT_REQUIRED))
    assert store.move(moved(t, S.TASK_STATE_COMPLETED))
    store.create(task("t2"), claims("m2"))
    assert store.holder("open", "total#2013-06") == "t2"


def test_change_writes_only_if_nobody_wrote_since_its_read(store: ReviewStore) -> None:
    t = task()
    store.create(t, claims())
    store.move(moved(t, S.TASK_STATE_INPUT_REQUIRED))

    def sneaky(read: Task) -> Task:
        # Someone else finishes the task between this edit's read and its write.
        assert store.move(moved(read, S.TASK_STATE_CANCELED))
        return moved(read, S.TASK_STATE_COMPLETED)

    assert store.change("t1", sneaky) is None
    assert state_of(store, "t1") == "TASK_STATE_CANCELED"        # the other write stands


def test_change_returns_what_it_stored_and_respects_a_declined_edit(store: ReviewStore) -> None:
    t = task()
    store.create(t, claims())
    assert store.change("t1", lambda read: None) is None
    assert store.change("gone", lambda read: read) is None
    done = store.change("t1", lambda read: moved(read, S.TASK_STATE_WORKING))
    assert done is not None and store.load("t1") == done
    assert store.change("t1", lambda read: moved(read, S.TASK_STATE_SUBMITTED)) is None  # backwards
    assert store.change("t1", lambda read: task("other")) is None                         # another id


# --- a new review over an older one of the same series and month (takeover) -----------------------

KEY = "total#2013-06"


def waiting(store: ReviewStore, tid: str = "t1", message: str = "m1", cap: int = 40) -> Task:
    """A review the worker finished with a verdict that waits for a planner."""
    t = task(tid)
    store.create(t, claims(message, cap=cap))
    assert store.move(moved(t, S.TASK_STATE_WORKING))
    assert store.move(moved(t, S.TASK_STATE_INPUT_REQUIRED))
    return t


def sign(read: Task) -> Task | None:
    """A planner's signature, as the request handler writes it: one ``change``."""
    if read.status.state != S.TASK_STATE_INPUT_REQUIRED:
        return None
    out = moved(read, S.TASK_STATE_COMPLETED)
    out.metadata.update({"signedBy": "ravi"})
    return out


def text_of(t: Task) -> str:
    return t.status.message.parts[0].text


def entries(store: ReviewStore) -> list[tuple[str, str]]:
    return [(e.task_id, e.state) for e in store.table.index(store.clock())]


def reopen_claim(store: ReviewStore, key: str) -> None:
    """A claim as a review completed before 17 Dec 2026 left it: still open (``closed`` false)."""
    table = store.table
    if isinstance(table, SqliteTable):
        with table._lock:
            table.db.execute("UPDATE items SET closed = 0 WHERE pk = ? AND sk = 'claim'",
                             (f"open#{key}",))
        return
    table.client.update_item(TableName=table.table, Key=table._claim_key("open", key),
                             UpdateExpression="SET closed = :no",
                             ExpressionAttributeValues={":no": {"BOOL": False}})


@pytest.mark.parametrize("running", [S.TASK_STATE_SUBMITTED, S.TASK_STATE_WORKING])
def test_a_running_review_is_never_taken_over(store: ReviewStore, running: int) -> None:
    t = task("t1")
    store.create(t, claims("m1"))
    if running != S.TASK_STATE_SUBMITTED:
        assert store.move(moved(t, running))
    before = store.table.read("t1")
    with pytest.raises(Conflict) as c:
        store.create(task("t2"), claims("m2"), replace="t1")
    assert (c.value.kind, c.value.task_id) == ("open", "t1")
    assert store.table.read("t1") == before and store.load("t2") is None
    assert store.holder("open", KEY) == "t1" and entries(store) == [("t1", S.Name(running))]
    store.create(task("t2"), claims("m2", period="2013-07"))     # m2 was not claimed either


def test_a_waiting_review_is_replaced_in_one_write(store: ReviewStore) -> None:
    waiting(store)
    store.clock.t += 1                                           # two instants: newest first
    new = task("t2")
    new.metadata.update({"requestedBy": "ravi"})
    assert store.create(new, claims("m2"), replace="t1") == "t1"  # the id it canceled
    old = store.load("t1")
    assert old.status.state == S.TASK_STATE_CANCELED and text_of(old) == ts.REPLACED
    assert dict(old.metadata) == {"replacedBy": "t2"}
    assert store.load("t2") == new
    assert store.holder("open", KEY) == "t2"
    assert entries(store) == [("t2", "TASK_STATE_SUBMITTED"), ("t1", "TASK_STATE_CANCELED")]
    with pytest.raises(Conflict) as c:                           # the new one holds the month now
        store.create(task("t3"), claims("m3"))
    assert (c.value.kind, c.value.task_id) == ("open", "t2")
    late = moved(store.load("t1"), S.TASK_STATE_COMPLETED)       # a planner's late signature
    assert store.change("t1", sign) is None and not store.move(late)
    assert state_of(store, "t1") == "TASK_STATE_CANCELED"


def test_a_full_day_leaves_the_waiting_review_as_it_was(store: ReviewStore) -> None:
    waiting(store, cap=1)
    before = store.table.read("t1")
    with pytest.raises(Conflict) as c:
        store.create(task("t2"), claims("m2", cap=1), replace="t1")
    assert c.value.kind == "cap"
    assert store.table.read("t1") == before                      # body, state, version: all as read
    assert state_of(store, "t1") == "TASK_STATE_INPUT_REQUIRED" and store.load("t2") is None
    assert store.holder("open", KEY) == "t1"
    assert entries(store) == [("t1", "TASK_STATE_INPUT_REQUIRED")]
    signed = store.change("t1", sign)                            # and it can still be signed
    assert signed is not None and state_of(store, "t1") == "TASK_STATE_COMPLETED"


def test_a_repeated_message_leaves_the_waiting_review_as_it_was(store: ReviewStore) -> None:
    waiting(store, message="m1")
    before = store.table.read("t1")
    with pytest.raises(Conflict) as c:
        store.create(task("t2"), claims("m1"), replace="t1")
    assert (c.value.kind, c.value.task_id) == ("message", "t1")
    assert store.table.read("t1") == before and store.load("t2") is None
    assert store.holder("open", KEY) == "t1"
    assert store.change("t1", sign) is not None


class SignsFirst:
    """The table, with a planner's signature landing between the store's read of the waiting
    review and the takeover's write (once): the race the takeover's ``ver`` condition is for."""

    def __init__(self, table: Any, clock: Any) -> None:
        self.table, self.signer = table, ReviewStore(table, clock=clock)
        self.signed: ts.Row | None = None
        self.creates = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self.table, name)

    def create(self, row: Any, ttl: int, claims: Any, now: float, takeover: Any = None) -> None:
        self.creates += 1
        if takeover is not None and takeover.old is not None and self.signed is None:
            assert self.signer.change(takeover.holder, sign) is not None
            self.signed = self.table.read(takeover.holder)
        return self.table.create(row, ttl, claims, now, takeover)


def test_a_review_signed_between_the_read_and_the_takeover_is_never_canceled(
        store: ReviewStore) -> None:
    """Both tables give the same outcome: the takeover's cancel finds a newer version and the
    whole transaction is refused; ``create`` looks once more, finds the review COMPLETED (a
    finished review frees its month) and opens the new one without canceling anything. The
    signature stands exactly as the signer wrote it."""
    waiting(store)
    racing = ReviewStore(SignsFirst(store.table, store.clock), clock=store.clock)
    assert racing.create(task("t2"), claims("m2"), replace="t1") is None   # nothing canceled
    assert racing.table.creates == 2                             # refused once, then landed
    signed = racing.table.signed
    assert signed is not None and signed.state == "TASK_STATE_COMPLETED"
    assert store.table.read("t1") == signed                      # never rewritten after the signer
    assert dict(store.load("t1").metadata) == {"signedBy": "ravi"}
    assert state_of(store, "t2") == "TASK_STATE_SUBMITTED"
    assert store.holder("open", KEY) == "t2"
    assert sorted(entries(store)) == [("t1", "TASK_STATE_COMPLETED"), ("t2", "TASK_STATE_SUBMITTED")]


def test_a_finished_review_that_still_holds_its_claim_gives_only_the_claim_away(
        store: ReviewStore) -> None:
    waiting(store)
    assert store.change("t1", sign) is not None
    reopen_claim(store, KEY)                                     # as a review signed before 17 Dec
    with pytest.raises(Conflict) as c:
        store.create(task("t2"), claims("m2"))                   # a plain create meets the claim
    assert (c.value.kind, c.value.task_id) == ("open", "t1")
    before = store.table.read("t1")
    assert store.create(task("t2"), claims("m2"), replace="t1") is None
    assert store.table.read("t1") == before                      # the finished review: untouched
    assert store.holder("open", KEY) == "t2" and state_of(store, "t2") == "TASK_STATE_SUBMITTED"


@pytest.mark.parametrize("stuck", [S.TASK_STATE_SUBMITTED, S.TASK_STATE_WORKING])
def test_a_stalled_running_review_gives_way_to_a_takeover(store: ReviewStore, stuck: int) -> None:
    t = task("t1")
    store.create(t, claims("m1"))
    if stuck != S.TASK_STATE_SUBMITTED:
        assert store.move(moved(t, stuck))
    store.clock.t += STALE_SECONDS + 10                          # its worker died
    assert store.create(task("t2"), claims("m2"), replace="t1") is None   # failed, not canceled
    failed = store.load("t1")
    assert failed.status.state == S.TASK_STATE_FAILED and text_of(failed) == STALLED
    assert store.holder("open", KEY) == "t2" and state_of(store, "t2") == "TASK_STATE_SUBMITTED"


def test_a_takeover_of_a_review_another_takeover_just_replaced_is_refused(store: ReviewStore) -> None:
    """The condition behind "two takeovers at the same instant", without threads (moto is not
    atomic under threads): the loser's write still names the waiting review it read, and the
    winner holds the claim by then. On both tables: refused, naming the winner, nothing written."""
    waiting(store)
    store.clock.t += 1
    stale = store._takeover("t1", claims("m3"), "t3", store.clock())   # the loser's read
    assert stale.old is not None
    assert store.create(task("t2"), claims("m2"), replace="t1") == "t1"  # the winner
    after = (store.table.read("t1"), store.table.read("t2"), entries(store))
    row = ts.Row(task_id="t3", body=ts.task_to_json(task("t3")), state="TASK_STATE_SUBMITTED",
                 ver=1, created=ts.stamp(store.clock()), lock=KEY, updated=ts.stamp(store.clock()))
    with pytest.raises(Conflict) as c:                           # the loser's own transaction
        store.table.create(row, int(store.clock() + 86400), claims("m3"), store.clock(), stale)
    assert (c.value.kind, c.value.task_id) == ("open", "t2")
    with pytest.raises(Conflict) as c:                           # and the store's call, read anew
        store.create(task("t3"), claims("m3"), replace="t1")
    assert (c.value.kind, c.value.task_id) == ("open", "t2")
    assert (store.table.read("t1"), store.table.read("t2"), entries(store)) == after
    assert store.load("t3") is None and store.holder("open", KEY) == "t2"
    store.create(task("t3"), claims("m3", period="2013-07"))     # m3 was not claimed either


REAL_TABLE = os.environ.get("DEMAND_TEST_TABLE", "")


@pytest.fixture(params=["sqlite", "dynamodb-real"])
def atomic(request) -> Any:
    """A store whose table is atomic under threads, and the names this test may use in it.

    The real table is a deployed one (``DEMAND_TEST_TABLE=aref-dev-demand-tasks`` with AWS
    credentials). The test writes under its own random names, counts against its own "day",
    so the real daily cap is untouched, and deletes its five items afterwards.
    """
    tag = f"test-{uuid.uuid4().hex[:12]}"
    if request.param == "sqlite":
        yield ReviewStore(SqliteTable(":memory:")), tag
        return
    if not REAL_TABLE:
        pytest.skip("set DEMAND_TEST_TABLE to a real DynamoDB table to run this on DynamoDB")
    table = DynamoTable(REAL_TABLE, boto3.client("dynamodb"))
    store = ReviewStore(table)
    try:
        yield store, tag
    finally:
        row = table.read(tag)
        keys = [table._claim_key("msg", message_key(tag)), table._claim_key("open", f"{tag}#2013-06"),
                {"pk": {"S": f"day#{tag}"}, "sk": {"S": "count"}}, table._task_key(tag)]
        if row is not None:
            keys.append({"pk": {"S": "index"}, "sk": {"S": f"{row.created}#{tag}"}})
        for key in keys:
            table.client.delete_item(TableName=REAL_TABLE, Key=key)


def test_eight_signers_at_the_same_instant_get_exactly_one_winner(atomic) -> None:
    store, tag = atomic
    t = task(tag)
    store.create(t, Claims(message=message_key(tag), open=f"{tag}#2013-06", day=tag, cap=40))
    assert store.move(moved(t, S.TASK_STATE_INPUT_REQUIRED))
    gate, results, errors = threading.Barrier(8), [], []

    def sign(who: int) -> None:
        def edit(read: Task) -> Task | None:
            if read.status.state != S.TASK_STATE_INPUT_REQUIRED:
                return None
            out = moved(read, S.TASK_STATE_COMPLETED)
            out.metadata.update({"signedBy": f"planner-{who}"})
            return out
        gate.wait()
        try:
            results.append(store.change(tag, edit))
        except Exception as exc:  # noqa: BLE001  a clash that never cleared: an error, never a second winner
            errors.append(exc)

    threads = [threading.Thread(target=sign, args=(i,)) for i in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    winners = [r for r in results if r is not None]
    assert len(winners) == 1, (len(winners), errors)
    assert len(results) + len(errors) == 8
    assert store.load(tag) == winners[0]


def test_two_takeovers_of_one_waiting_review_at_the_same_instant_get_exactly_one_winner(
        atomic) -> None:
    store, tag = atomic
    key = f"{tag}#2013-06"
    t = task(tag)
    store.create(t, Claims(message=message_key(tag), open=key, day=tag, cap=40))
    assert store.move(moved(t, S.TASK_STATE_INPUT_REQUIRED))
    news = [f"{tag}-a", f"{tag}-b"]
    gate, won, lost, other = threading.Barrier(2), [], [], []

    def take(tid: str) -> None:
        gate.wait()
        try:
            won.append((tid, store.create(task(tid), Claims(message=message_key(tid), open=key,
                                                            day=tag, cap=40), replace=tag)))
        except Conflict as c:
            lost.append((tid, c.kind, c.task_id))
        except Exception as exc:  # noqa: BLE001  kept to show in the failure, never swallowed
            other.append(exc)

    try:
        threads = [threading.Thread(target=take, args=(n,)) for n in news]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        assert len(won) == 1, (won, lost, other)
        (winner, canceled), = won
        assert canceled == tag
        assert lost == [(next(n for n in news if n != winner), "open", winner)], (lost, other)
        assert [n for n in news if store.load(n) is not None] == [winner]   # one new review
        assert state_of(store, tag) == "TASK_STATE_CANCELED"
        assert dict(store.load(tag).metadata) == {"replacedBy": winner}
        assert store.holder("open", key) == winner
    finally:
        if isinstance(store.table, DynamoTable):                 # the real table: our extra items
            table = store.table
            for n in news:
                row = table.read(n)
                keys = [table._claim_key("msg", message_key(n)), table._task_key(n)]
                if row is not None:
                    keys.append({"pk": {"S": "index"}, "sk": {"S": f"{row.created}#{n}"}})
                for k in keys:
                    table.client.delete_item(TableName=REAL_TABLE, Key=k)


# --- a review nobody is working on -----------------------------------------------------------------

@pytest.mark.parametrize("stuck", [S.TASK_STATE_SUBMITTED, S.TASK_STATE_WORKING])
def test_a_review_with_no_write_for_longer_than_a_worker_lives_is_failed_on_read(
        store: ReviewStore, stuck: int) -> None:
    t = task()
    store.create(t, claims())
    if stuck != S.TASK_STATE_SUBMITTED:
        store.move(moved(t, stuck))
    store.clock.t += STALE_SECONDS - 5
    assert state_of(store, "t1") == S.Name(stuck)                # not yet
    store.clock.t += 10
    failed = store.load("t1")
    assert failed.status.state == S.TASK_STATE_FAILED
    assert failed.status.message.parts[0].text == STALLED
    store.create(task("t2"), claims("m2"))                       # and the month is free again
    assert not store.move(moved(t, S.TASK_STATE_INPUT_REQUIRED))  # a late worker is refused


def test_each_worker_write_keeps_the_review_alive(store: ReviewStore) -> None:
    t = task()
    store.create(t, claims())
    for _ in range(4):                                           # 4 x 10 min, a write each time
        store.clock.t += 600
        assert store.move(moved(t, S.TASK_STATE_WORKING))
    assert state_of(store, "t1") == "TASK_STATE_WORKING"


def test_a_review_waiting_for_a_planner_never_goes_stale(store: ReviewStore) -> None:
    t = task()
    store.create(t, claims())
    store.move(moved(t, S.TASK_STATE_INPUT_REQUIRED))
    store.clock.t += 30 * 86400
    assert state_of(store, "t1") == "TASK_STATE_INPUT_REQUIRED"


def test_everything_expires_after_ninety_days(store: ReviewStore) -> None:
    t = task()
    store.create(t, claims())
    store.move(moved(t, S.TASK_STATE_INPUT_REQUIRED))
    store.clock.t += 91 * 86400
    assert store.load("t1") is None
    store.create(task("t2"), claims("m1"))                       # even the same message and month


# --- the SDK's TaskStore ---------------------------------------------------------------------------

async def _save(store: ReviewStore, t: Task) -> None:
    await store.save(t)


def run(coro: Any) -> Any:
    import asyncio
    return asyncio.run(coro)


def test_the_sdk_is_told_when_its_write_lost_the_race(store: ReviewStore) -> None:
    t = task()
    run(store.save(t))                                           # a first save creates
    assert run(store.get("t1")) == t
    store.move(moved(t, S.TASK_STATE_COMPLETED))                 # another writer finishes it
    with pytest.raises(ConcurrentTaskModificationError):
        run(store.save(moved(t, S.TASK_STATE_WORKING)))          # the SDK's older copy
    assert state_of(store, "t1") == "TASK_STATE_COMPLETED"
    with pytest.raises(NotImplementedError):
        run(store.delete("t1"))


def test_list_is_newest_first_filtered_and_paged(store: ReviewStore) -> None:
    for i in range(5):
        store.clock.t += 1
        store.create(task(f"t{i}", ctx="a" if i % 2 else "b"))
    store.move(moved(task("t4", ctx="b"), S.TASK_STATE_WORKING))
    everything = run(store.list(ListTasksRequest()))
    assert [t.id for t in everything.tasks] == ["t4", "t3", "t2", "t1", "t0"]
    assert everything.total_size == 5 and everything.next_page_token == ""
    assert [t.id for t in run(store.list(ListTasksRequest(context_id="a"))).tasks] == ["t3", "t1"]
    working = run(store.list(ListTasksRequest(status=S.TASK_STATE_WORKING)))
    assert [t.id for t in working.tasks] == ["t4"]
    first = run(store.list(ListTasksRequest(page_size=2)))
    assert [t.id for t in first.tasks] == ["t4", "t3"] and first.next_page_token
    second = run(store.list(ListTasksRequest(page_size=2, page_token=first.next_page_token)))
    assert [t.id for t in second.tasks] == ["t2", "t1"]


# --- DynamoDB only ----------------------------------------------------------------------------------

class Recording:
    """A DynamoDB client that records each call's name and can fail a transaction on demand."""

    def __init__(self, real: Any, cancel_with: list[list[str]] | None = None) -> None:
        self.real, self.calls, self.cancel_with = real, [], list(cancel_with or [])
        self.exceptions = real.exceptions

    def __getattr__(self, name: str) -> Any:
        target = getattr(self.real, name)

        def call(**kw: Any) -> Any:
            self.calls.append(name)
            if name == "transact_write_items" and self.cancel_with:
                codes = self.cancel_with.pop(0)
                raise self.real.exceptions.TransactionCanceledException(
                    {"Error": {"Code": "TransactionCanceledException", "Message": "canceled"},
                     "CancellationReasons": [{"Code": c} for c in codes]}, "TransactWriteItems")
            return target(**kw)
        return call


def test_a_clash_with_another_transaction_is_tried_again_not_reported(dynamo, monkeypatch) -> None:
    monkeypatch.setattr(time, "sleep", lambda s: None)
    client = Recording(dynamo, cancel_with=[["None", "None", "TransactionConflict", "None", "None"]] * 2)
    store = ReviewStore(DynamoTable(TABLE, client))
    store.create(task("t1"), claims())                           # two clashes, then it lands
    assert client.calls.count("transact_write_items") == 3
    assert state_of(store, "t1") == "TASK_STATE_SUBMITTED"


def test_a_clash_that_never_clears_surfaces_as_an_error_not_as_a_refusal(dynamo, monkeypatch) -> None:
    monkeypatch.setattr(time, "sleep", lambda s: None)
    client = Recording(dynamo, cancel_with=[["TransactionConflict"] * 5] * CONFLICT_TRIES)
    store = ReviewStore(DynamoTable(TABLE, client))
    with pytest.raises(dynamo.exceptions.TransactionCanceledException):
        store.create(task("t1"), claims())
    assert client.calls.count("transact_write_items") == CONFLICT_TRIES


def test_a_failed_condition_is_never_retried(dynamo) -> None:
    client = Recording(dynamo)
    store = ReviewStore(DynamoTable(TABLE, client))
    store.create(task("t1"), claims("m1"))
    client.calls.clear()
    with pytest.raises(Conflict):
        store.create(task("t2"), claims("m1"))
    assert client.calls.count("transact_write_items") == 1


def test_the_store_uses_only_the_item_actions_its_role_allows(dynamo) -> None:
    """infra/modules/app/demand.tf grants GetItem, PutItem, UpdateItem, Query and
    ConditionCheckItem (what a transaction's writes are authorised as). No Scan, no delete."""
    client = Recording(dynamo)
    store = ReviewStore(DynamoTable(TABLE, client))
    t = task()
    store.create(t, claims())
    store.move(moved(t, S.TASK_STATE_WORKING))
    store.change("t1", lambda read: moved(read, S.TASK_STATE_FAILED))
    store.holder("open", "total#2013-06")
    run(store.list(ListTasksRequest()))
    assert set(client.calls) <= {"get_item", "transact_write_items", "query"}
