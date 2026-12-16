"""The demand agent's task store (demand_agent/taskstore.py): the same contract on both tables.

Every test in the first part runs twice: on ``SqliteTable`` (local mode) and on ``DynamoTable``
against moto's in-process DynamoDB (the cloud's table: pk/sk strings, ``ttl``, transactions).
So the rules the design leans on are proved on the table the cloud uses, not only on the
stand-in: all-or-nothing opening, forward-only states, a refused write when someone else
wrote first, and a stalled review failed on the next read.

One test needs a table that is atomic under real threads: eight signers at the same instant.
moto is not (it checks a condition and writes in two steps with no lock; CI on Linux saw two
winners), so that test runs on SQLite and, when ``DEMAND_TEST_TABLE`` names one, on a real
DynamoDB table. The write's condition itself is proved on moto without threads, by
``test_change_writes_only_if_nobody_wrote_since_its_read``.

The second part is DynamoDB only: what a transaction clash is, and what the function's IAM
policy must allow (no Scan, no DeleteItem).
"""

from __future__ import annotations

import os
import threading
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
    monkeypatch.setattr(ts.time, "time", clock)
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


@pytest.mark.parametrize("end", [S.TASK_STATE_REJECTED, S.TASK_STATE_FAILED, S.TASK_STATE_CANCELED])
def test_a_review_that_ends_without_a_verdict_frees_its_series_and_month(
        store: ReviewStore, end: int) -> None:
    t = task("t1")
    store.create(t, claims("m1"))
    assert store.move(moved(t, end))
    store.create(task("t2"), claims("m2"))                       # the same series and month again
    assert store.holder("open", "total#2013-06") == "t2"


def test_a_completed_review_keeps_its_series_and_month(store: ReviewStore) -> None:
    t = task("t1")
    store.create(t, claims("m1"))
    store.move(moved(t, S.TASK_STATE_INPUT_REQUIRED))
    store.move(moved(t, S.TASK_STATE_COMPLETED))
    with pytest.raises(Conflict) as c:
        store.create(task("t2"), claims("m2"))
    assert (c.value.kind, c.value.task_id) == ("open", "t1")     # the review of record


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
    monkeypatch.setattr(ts.time, "sleep", lambda s: None)
    client = Recording(dynamo, cancel_with=[["None", "None", "TransactionConflict", "None", "None"]] * 2)
    store = ReviewStore(DynamoTable(TABLE, client))
    store.create(task("t1"), claims())                           # two clashes, then it lands
    assert client.calls.count("transact_write_items") == 3
    assert state_of(store, "t1") == "TASK_STATE_SUBMITTED"


def test_a_clash_that_never_clears_surfaces_as_an_error_not_as_a_refusal(dynamo, monkeypatch) -> None:
    monkeypatch.setattr(ts.time, "sleep", lambda s: None)
    client = Recording(dynamo, cancel_with=[["TransactionConflict"] * 5] * ts.CONFLICT_TRIES)
    store = ReviewStore(DynamoTable(TABLE, client))
    with pytest.raises(dynamo.exceptions.TransactionCanceledException):
        store.create(task("t1"), claims())
    assert client.calls.count("transact_write_items") == ts.CONFLICT_TRIES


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
