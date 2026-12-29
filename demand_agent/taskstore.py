"""The task table: every review is an A2A ``Task``, kept as JSON in one DynamoDB table.

The SDK ships no DynamoDB task store, so this is ours. ``ReviewStore`` is the SDK's
``TaskStore`` (the front door's request handler reads and writes through it) and also the
worker's and the door's plain synchronous store. It holds the rules; a ``Table`` holds the
items. Two tables: ``DynamoTable`` (the cloud) and ``SqliteTable`` (local mode). The same
contract tests run against both (``tests/demand_agent/test_demand_store.py``; DynamoDB through ``moto``).

**Items** (one table, ``pk``/``sk`` strings, ``ttl`` in epoch seconds):

=====================================  ==========================================================
key                                    attributes
=====================================  ==========================================================
``task#<task id>`` / ``task``          ``body`` (the Task as camelCase JSON, the wire's own
                                       shape), ``state``, ``ver`` (a counter), ``created``,
                                       ``updated``, ``lock`` (the open-review key, if any), ``ttl``
``index`` / ``<created>#<task id>``    ``task_id``, ``state``, ``ctx``, ``updated``, ``ttl``: one
                                       partition, newest first, for ListTasks
``msg#<sha256 of messageId>`` /        ``task_id``, ``ttl``: the message was seen (idempotency)
``claim``
``open#<series_id>#<period>`` /        ``task_id``, ``closed``, ``ttl``: the open review of that
``claim``                              series and month (running, or waiting for a planner)
``day#<YYYY-MM-DD>`` / ``count``       ``n``, ``ttl``: reviews accepted that UTC day
=====================================  ==========================================================

**Which writes are conditional, and on what:**

* opening a review is ONE transaction: the message claim (no live claim), the open claim
  (none, or closed, or expired), the day counter (``n < cap``), the task (no such task) and
  its index entry. Two racing calls cannot both pass a claim; a failed check writes nothing;
* every later write of a task is a transaction conditional on ``ver`` being the version just
  read, and the new state must be allowed from the stored one (``may_move``): a state never
  moves backwards and a finished task (completed, rejected, failed, canceled) is never
  written again. The index entry moves with it, and a review that ends, in any of the four
  ways, closes its open claim in the same transaction, so that series and month can be
  reviewed again;
* a new review of a series and month whose claim another review still holds is a
  **takeover** (``ReviewStore.create(..., replace=<that review>)``), still ONE transaction.
  A review that is running is never taken over: the new one is refused and the caller reads
  the running one. A review that waits for a demand planner is replaced: it is set CANCELED
  (conditional on its ``ver``) and the claim passes to the new task, together or not at all,
  so a full day, a repeated message or a signature given in the same instant leaves the
  waiting review exactly as it was. A finished review that still holds its claim (one
  completed before 17 Dec 2026, when a completed review kept it) only hands the claim over.

* a planner's sign-off, and any other edit that must rest on what was just read, goes through
  ``ReviewStore.change``: read the task, build its next version, write it only if ``ver`` is
  still the one read. One write, or nothing.

**Two writers, no lost update.** The front door and the worker write the same task from two
functions. Neither can overwrite the other: a write that lost the race is refused (``Stale``),
and for the SDK's own writes the store raises the SDK's ``ConcurrentTaskModificationError``,
which makes it reload the task instead of writing its older copy.

**A review nobody is working on does not stay "working".** The worker function has a hard time
limit; if AWS stops it (or never starts it), no code runs to mark the task. So every read
checks: a task still SUBMITTED or WORKING whose last write is older than ``STALE_SECONDS``
(longer than the worker can live) is set FAILED there and then, by the same conditional
write, and its series and month can be asked again. No scheduler, nothing running when idle.

Two transactions that touch the same item at the same instant (two reviews opened in the
same millisecond share the day counter) are told ``TransactionConflict`` by DynamoDB, which
is not a failed condition: the write is tried again a few times.

Every item expires after 90 days (the day counter after 3). DynamoDB deletes expired items
late, so every read here also checks ``ttl``.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import random
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from a2a.server.cluster.task_store import ConcurrentTaskModificationError
from a2a.server.context import ServerCallContext
from a2a.server.tasks import TaskStore
from a2a.types import (
    ListTasksRequest,
    ListTasksResponse,
    Message,
    Part,
    Role,
    Task,
    TaskState,
    TaskStatus,
)
from google.protobuf.json_format import MessageToJson, Parse

TTL_DAYS = 90
DAY_TTL_DAYS = 3
DEFAULT_PAGE = 50
S = TaskState
TERMINAL = frozenset({S.TASK_STATE_COMPLETED, S.TASK_STATE_CANCELED, S.TASK_STATE_FAILED,
                      S.TASK_STATE_REJECTED})
# Only the worker moves a task out of these two. Its function lives 600 s at most
# (infra/modules/app/demand.tf), so after STALE_SECONDS without a write nobody is working on it.
UNATTENDED = frozenset({"TASK_STATE_SUBMITTED", "TASK_STATE_WORKING"})
STALE_SECONDS = 15 * 60
STALLED = ("The review stopped before it finished. Nothing was changed; ask for it again.")
REPLACED = "Replaced by a newer review of the same series and month."
WAITING = "TASK_STATE_INPUT_REQUIRED"
CONFLICT_TRIES = 4                # a write that met another transaction is tried this often
_RANK = {S.TASK_STATE_SUBMITTED: 1, S.TASK_STATE_WORKING: 2, S.TASK_STATE_INPUT_REQUIRED: 3}


def may_move(old: int, new: int) -> bool:
    """Forward only: a finished task is final; a live one may stay, move on, or finish."""
    if old in TERMINAL:
        return False
    if new in TERMINAL:
        return True
    return new in _RANK and _RANK[new] >= _RANK.get(old, 0)


def name(state: int) -> str:
    return S.Name(state)


def task_to_json(task: Task) -> str:
    return MessageToJson(task, indent=None)      # camelCase field names, as on the wire


def task_from_json(text: str) -> Task:
    return Parse(text, Task())


def stamp(at: float) -> str:
    """Fixed-width UTC time, so text order is time order (the index sort key)."""
    return datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def message_key(message_id: str) -> str:
    """A message id is any string the caller chose: hashed, it is a safe, short key."""
    return hashlib.sha256(message_id.encode("utf-8")).hexdigest()


class Conflict(Exception):
    """Opening refused by a claim: ``kind`` is message, open, cap or exists."""

    def __init__(self, kind: str, task_id: str | None = None) -> None:
        super().__init__(kind)
        self.kind, self.task_id = kind, task_id


class Stale(Exception):
    """The item changed since it was read: the write was not made."""


@dataclass(frozen=True)
class Row:
    task_id: str
    body: str
    state: str
    ver: int
    created: str
    ctx: str = ""
    lock: str | None = None
    updated: str = ""                # the last write, as ``stamp``; "" reads as the creation time


@dataclass(frozen=True)
class Entry:
    sk: str
    task_id: str
    state: str
    ctx: str
    updated: str


@dataclass(frozen=True)
class Claims:
    """What opening a review must claim, all or nothing."""
    message: str              # message_key(messageId)
    open: str                 # "<series_id>#<period>"
    day: str                  # YYYY-MM-DD, UTC
    cap: int


@dataclass(frozen=True)
class Takeover:
    """Opening a review over an older one of the same series and month. The open claim may
    then also be ``holder``'s. ``old`` set: that review still waits for a planner; it becomes
    ``body`` (CANCELED) in the same transaction, if its ``ver`` is still the one read."""
    holder: str
    old: Row | None = None
    body: str = ""
    updated: str = ""


class Table(Protocol):
    def read(self, task_id: str) -> Row | None: ...
    def create(self, row: Row, ttl: int, claims: Claims | None, now: float,
               takeover: Takeover | None = None) -> None: ...
    def write(self, old: Row, body: str, state: str, updated: str, close_lock: bool) -> None: ...
    def holder(self, kind: str, key: str) -> str | None: ...
    def index(self, now: float) -> list[Entry]: ...


# --- DynamoDB ----------------------------------------------------------------------------------

_N = {"#s": "state", "#t": "ttl"}        # both are DynamoDB reserved words


def _s(v: str) -> dict[str, str]:
    return {"S": v}


def _n(v: int | float) -> dict[str, str]:
    return {"N": str(int(v))}


class DynamoTable:
    """The table in DynamoDB, through the low-level client (strings in, strings out).

    Only item actions are used (GetItem, PutItem, UpdateItem, Query, and TransactWriteItems,
    which IAM authorises as those plus ConditionCheckItem): no Scan, no DeleteItem."""

    def __init__(self, table: str, client: Any = None) -> None:
        self.table = table
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3
            self._client = boto3.client("dynamodb")
        return self._client

    def _transact(self, items: list[dict[str, Any]]) -> None:
        """One transaction. A clash with another transaction on the same item is not a failed
        condition (nothing was decided), so it is tried again; anything else is raised."""
        for attempt in range(1, CONFLICT_TRIES + 1):
            try:
                self.client.transact_write_items(TransactItems=items)
                return
            except self.client.exceptions.TransactionCanceledException as exc:
                codes = [r.get("Code") for r in exc.response.get("CancellationReasons", [])]
                clash = "TransactionConflict" in codes and "ConditionalCheckFailed" not in codes
                if not clash or attempt == CONFLICT_TRIES:
                    raise
                time.sleep(random.uniform(0.02, 0.05) * 2 ** attempt)  # noqa: S311  jitter, not a secret

    @staticmethod
    def _task_key(task_id: str) -> dict[str, Any]:
        return {"pk": _s(f"task#{task_id}"), "sk": _s("task")}

    @staticmethod
    def _claim_key(kind: str, key: str) -> dict[str, Any]:
        return {"pk": _s(f"{kind}#{key}"), "sk": _s("claim")}

    def read(self, task_id: str) -> Row | None:
        item = self.client.get_item(TableName=self.table, Key=self._task_key(task_id),
                                    ConsistentRead=True).get("Item")
        if item is None or int(item["ttl"]["N"]) < time.time():
            return None
        return Row(task_id=task_id, body=item["body"]["S"], state=item["state"]["S"],
                   ver=int(item["ver"]["N"]), created=item["created"]["S"],
                   ctx=item.get("ctx", {}).get("S", ""), lock=item.get("lock", {}).get("S"),
                   updated=item.get("updated", {}).get("S", ""))

    def create(self, row: Row, ttl: int, claims: Claims | None, now: float,
               takeover: Takeover | None = None) -> None:
        items: list[dict[str, Any]] = []
        if claims is not None:
            live = {":now": _n(now)}
            free = "attribute_not_exists(pk) OR closed = :yes OR #t < :now"
            mine = {**live, ":yes": {"BOOL": True}}
            if takeover is not None:               # the claim may also be the older review's
                free += " OR task_id = :old"
                mine[":old"] = _s(takeover.holder)
            items += [
                {"Put": {"TableName": self.table, "Item": {
                    **self._claim_key("msg", claims.message), "task_id": _s(row.task_id),
                    "ttl": _n(ttl)},
                    "ConditionExpression": "attribute_not_exists(pk) OR #t < :now",
                    "ExpressionAttributeNames": {"#t": "ttl"}, "ExpressionAttributeValues": live}},
                {"Put": {"TableName": self.table, "Item": {
                    **self._claim_key("open", claims.open), "task_id": _s(row.task_id),
                    "closed": {"BOOL": False}, "ttl": _n(ttl)},
                    "ConditionExpression": free,
                    "ExpressionAttributeNames": {"#t": "ttl"},
                    "ExpressionAttributeValues": mine}},
                {"Update": {"TableName": self.table,
                            "Key": {"pk": _s(f"day#{claims.day}"), "sk": _s("count")},
                            "UpdateExpression": "ADD n :one SET #t = :ttl",
                            "ConditionExpression": "attribute_not_exists(n) OR n < :cap",
                            "ExpressionAttributeNames": {"#t": "ttl"},
                            "ExpressionAttributeValues": {
                                ":one": _n(1), ":cap": _n(claims.cap),
                                ":ttl": _n(now + DAY_TTL_DAYS * 86400)}}},
            ]
        task_item = {**self._task_key(row.task_id), "body": _s(row.body), "state": _s(row.state),
                     "ver": _n(row.ver), "created": _s(row.created), "updated": _s(row.created),
                     "ctx": _s(row.ctx), "ttl": _n(ttl)}
        if row.lock:
            task_item["lock"] = _s(row.lock)
        items += [
            {"Put": {"TableName": self.table, "Item": task_item,
                     "ConditionExpression": "attribute_not_exists(pk)"}},
            {"Put": {"TableName": self.table, "Item": {
                "pk": _s("index"), "sk": _s(f"{row.created}#{row.task_id}"),
                "task_id": _s(row.task_id), "state": _s(row.state), "ctx": _s(row.ctx),
                "updated": _s(row.created), "ttl": _n(ttl)}}},
        ]
        old = takeover.old if takeover is not None and claims is not None else None
        if old is not None and takeover is not None:
            canceled = name(S.TASK_STATE_CANCELED)
            items += [                       # the waiting review, canceled in this transaction
                {"Update": {"TableName": self.table, "Key": self._task_key(old.task_id),
                            "UpdateExpression": "SET body = :b, #s = :s, ver = :nv, updated = :u",
                            "ConditionExpression": "ver = :v",
                            "ExpressionAttributeNames": {"#s": "state"},
                            "ExpressionAttributeValues": {
                                ":b": _s(takeover.body), ":s": _s(canceled),
                                ":nv": _n(old.ver + 1), ":v": _n(old.ver),
                                ":u": _s(takeover.updated)}}},
                {"Update": {"TableName": self.table,
                            "Key": {"pk": _s("index"), "sk": _s(f"{old.created}#{old.task_id}")},
                            "UpdateExpression": "SET #s = :s, updated = :u",
                            "ConditionExpression": "attribute_exists(pk)",
                            "ExpressionAttributeNames": {"#s": "state"},
                            "ExpressionAttributeValues": {":s": _s(canceled),
                                                          ":u": _s(takeover.updated)}}},
            ]
        try:
            self._transact(items)
        except self.client.exceptions.TransactionCanceledException as exc:
            reasons = [r.get("Code") for r in exc.response.get("CancellationReasons", [])]
            failed = [i for i, code in enumerate(reasons) if code == "ConditionalCheckFailed"]
            kinds = (["message", "open", "cap"] if claims is not None else []) + ["exists", "exists"]
            if old is not None:
                kinds += ["open", "open"]    # the waiting review changed: it holds the claim still
            if not failed:
                raise                        # not a condition: a real error, let it surface
            kind = kinds[failed[0]]          # the order above is the order of precedence
            held = {"message": ("msg", claims.message if claims else ""),
                    "open": ("open", claims.open if claims else "")}.get(kind)
            raise Conflict(kind, self.holder(*held) if held else None) from None

    def write(self, old: Row, body: str, state: str, updated: str, close_lock: bool) -> None:
        items: list[dict[str, Any]] = [
            {"Update": {"TableName": self.table, "Key": self._task_key(old.task_id),
                        "UpdateExpression": "SET body = :b, #s = :s, ver = :nv, updated = :u",
                        "ConditionExpression": "ver = :v",
                        "ExpressionAttributeNames": {"#s": "state"},
                        "ExpressionAttributeValues": {":b": _s(body), ":s": _s(state),
                                                      ":nv": _n(old.ver + 1), ":v": _n(old.ver),
                                                      ":u": _s(updated)}}},
            {"Update": {"TableName": self.table,
                        "Key": {"pk": _s("index"), "sk": _s(f"{old.created}#{old.task_id}")},
                        "UpdateExpression": "SET #s = :s, updated = :u",
                        "ConditionExpression": "attribute_exists(pk)",
                        "ExpressionAttributeNames": {"#s": "state"},
                        "ExpressionAttributeValues": {":s": _s(state), ":u": _s(updated)}}},
        ]
        if close_lock and old.lock:
            items.append({"Update": {
                "TableName": self.table, "Key": self._claim_key("open", old.lock),
                "UpdateExpression": "SET closed = :yes", "ConditionExpression": "task_id = :id",
                "ExpressionAttributeValues": {":yes": {"BOOL": True}, ":id": _s(old.task_id)}}})
        try:
            self._transact(items)
        except self.client.exceptions.TransactionCanceledException as exc:
            reasons = [r.get("Code") for r in exc.response.get("CancellationReasons", [])]
            if reasons and reasons[0] == "ConditionalCheckFailed":
                raise Stale(old.task_id) from None
            if len(reasons) > 2 and reasons[2] == "ConditionalCheckFailed":
                # A newer review took the claim (this one's lock had expired): write without it.
                return self.write(old, body, state, updated, close_lock=False)
            raise

    def holder(self, kind: str, key: str) -> str | None:
        item = self.client.get_item(TableName=self.table, Key=self._claim_key(kind, key),
                                    ConsistentRead=True).get("Item")
        return item["task_id"]["S"] if item else None

    def index(self, now: float) -> list[Entry]:
        args: dict[str, Any] = {
            "TableName": self.table, "ConsistentRead": True, "ScanIndexForward": False,
            "KeyConditionExpression": "pk = :p", "ExpressionAttributeValues": {":p": _s("index")}}
        out: list[Entry] = []
        while True:
            page = self.client.query(**args)
            for it in page.get("Items", []):
                if int(it["ttl"]["N"]) >= now:
                    out.append(Entry(sk=it["sk"]["S"], task_id=it["task_id"]["S"],
                                     state=it["state"]["S"], ctx=it.get("ctx", {}).get("S", ""),
                                     updated=it.get("updated", {}).get("S", "")))
            if "LastEvaluatedKey" not in page:
                return out
            args["ExclusiveStartKey"] = page["LastEvaluatedKey"]


# --- SQLite (local mode) -------------------------------------------------------------------------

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

    def create(self, row: Row, ttl: int, claims: Claims | None, now: float,
               takeover: Takeover | None = None) -> None:
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                if claims is not None:
                    if (m := self._live(f"msg#{claims.message}", "claim", now)) is not None:
                        raise Conflict("message", m[0])
                    o = self._live(f"open#{claims.open}", "claim", now)
                    if (o is not None and not o[1]
                            and not (takeover is not None and o[0] == takeover.holder)):
                        raise Conflict("open", o[0])
                    d = self._live(f"day#{claims.day}", "count", now)
                    if (d[2] if d else 0) >= claims.cap:
                        raise Conflict("cap")
                    self.db.execute("INSERT OR REPLACE INTO items (pk, sk, task_id, ttl) "
                                    "VALUES (?, 'claim', ?, ?)",
                                    (f"msg#{claims.message}", row.task_id, ttl))
                    self.db.execute("INSERT OR REPLACE INTO items (pk, sk, task_id, closed, ttl) "
                                    "VALUES (?, 'claim', ?, 0, ?)",
                                    (f"open#{claims.open}", row.task_id, ttl))
                    self.db.execute("INSERT OR REPLACE INTO items (pk, sk, n, ttl) VALUES "
                                    "(?, 'count', ?, ?)", (f"day#{claims.day}",
                                                           (d[2] if d else 0) + 1,
                                                           int(now + DAY_TTL_DAYS * 86400)))
                if self._live(f"task#{row.task_id}", "task", 0) is not None:
                    raise Conflict("exists")
                self.db.execute("INSERT INTO items (pk, sk, body, state, ver, created, updated, ctx,"
                                " lock, ttl) VALUES (?, 'task', ?, ?, ?, ?, ?, ?, ?, ?)",
                                (f"task#{row.task_id}", row.body, row.state, row.ver, row.created,
                                 row.created, row.ctx, row.lock, ttl))
                self.db.execute("INSERT INTO items (pk, sk, task_id, state, ctx, updated, ttl) "
                                "VALUES ('index', ?, ?, ?, ?, ?, ?)",
                                (f"{row.created}#{row.task_id}", row.task_id, row.state, row.ctx,
                                 row.created, ttl))
                old = takeover.old if takeover is not None and claims is not None else None
                if old is not None and takeover is not None:
                    canceled = name(S.TASK_STATE_CANCELED)
                    cur = self.db.execute(
                        "UPDATE items SET body = ?, state = ?, ver = ?, updated = ? "
                        "WHERE pk = ? AND sk = 'task' AND ver = ?",
                        (takeover.body, canceled, old.ver + 1, takeover.updated,
                         f"task#{old.task_id}", old.ver))
                    if cur.rowcount != 1:        # it changed: it holds the claim still
                        raise Conflict("open", old.task_id)
                    self.db.execute("UPDATE items SET state = ?, updated = ? WHERE pk = 'index' "
                                    "AND sk = ?", (canceled, takeover.updated,
                                                   f"{old.created}#{old.task_id}"))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def write(self, old: Row, body: str, state: str, updated: str, close_lock: bool) -> None:
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                cur = self.db.execute("UPDATE items SET body = ?, state = ?, ver = ?, updated = ? "
                                      "WHERE pk = ? AND sk = 'task' AND ver = ?",
                                      (body, state, old.ver + 1, updated, f"task#{old.task_id}",
                                       old.ver))
                if cur.rowcount != 1:
                    raise Stale(old.task_id)
                self.db.execute("UPDATE items SET state = ?, updated = ? WHERE pk = 'index' AND "
                                "sk = ?", (state, updated, f"{old.created}#{old.task_id}"))
                if close_lock and old.lock:
                    self.db.execute("UPDATE items SET closed = 1 WHERE pk = ? AND sk = 'claim' AND "
                                    "task_id = ?", (f"open#{old.lock}", old.task_id))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def holder(self, kind: str, key: str) -> str | None:
        with self._lock:
            r = self.db.execute("SELECT task_id FROM items WHERE pk = ? AND sk = 'claim'",
                                (f"{kind}#{key}",)).fetchone()
        return r[0] if r else None

    def index(self, now: float) -> list[Entry]:
        with self._lock:
            rows = self.db.execute("SELECT sk, task_id, state, ctx, updated FROM items WHERE "
                                   "pk = 'index' AND ttl >= ? ORDER BY sk DESC", (now,)).fetchall()
        return [Entry(*r) for r in rows]


# --- the store ---------------------------------------------------------------------------------

class ReviewStore(TaskStore):
    """The SDK's task store, and the synchronous store of the worker and the door."""

    def __init__(self, table: Table, clock: Any = time.time,
                 stale_seconds: float = STALE_SECONDS) -> None:
        self.table, self.clock, self.stale_seconds = table, clock, stale_seconds

    # --- reading: every read goes through here, so a stalled review is seen as what it is ---
    def _row(self, task_id: str) -> Row | None:
        row = self.table.read(task_id)
        if row is None or row.state not in UNATTENDED:
            return row
        if (row.updated or row.created) >= stamp(self.clock() - self.stale_seconds):
            return row
        # Nobody has written for longer than a worker can live: fail it, by the same
        # conditional write as any other (if the worker wrote just now, this is refused).
        task = task_from_json(row.body)
        now = self.clock()
        task.status.CopyFrom(TaskStatus(state=S.TASK_STATE_FAILED))
        task.status.message.CopyFrom(Message(
            role=Role.ROLE_AGENT, message_id=str(uuid.uuid4()), task_id=task.id,
            context_id=task.context_id, parts=[Part(text=STALLED)]))
        task.status.timestamp.FromDatetime(datetime.fromtimestamp(now, UTC))
        with contextlib.suppress(Stale):    # the worker wrote just now: its write stands
            self.table.write(row, task_to_json(task), name(S.TASK_STATE_FAILED), stamp(now),
                             close_lock=True)
        return self.table.read(task_id)

    # synchronous: the worker, the door, the executor's own writes
    def load(self, task_id: str) -> Task | None:
        row = self._row(task_id)
        return task_from_json(row.body) if row else None

    def create(self, task: Task, claims: Claims | None = None,
               replace: str | None = None) -> str | None:
        """Store a new task (with its claims, if opening a review). Raises ``Conflict``.

        ``replace``: the review that holds this series and month's claim (the ``task_id`` of an
        earlier ``Conflict("open")``). Running: refused again, ``Conflict("open")``. Waiting
        for a planner: set CANCELED in the same transaction as the new task. Finished: only the
        claim passes. Returns the id of the review this call canceled, else None."""
        if claims is not None and claims.cap <= 0:
            raise Conflict("cap")            # a cap of 0 takes no review, on either table
        now = self.clock()
        created = stamp(now)
        row = Row(task_id=task.id, body=task_to_json(task), state=name(task.status.state), ver=1,
                  created=created, ctx=task.context_id, lock=claims.open if claims else None,
                  updated=created)
        ttl = int(now + TTL_DAYS * 86400)
        if replace is None or claims is None:
            self.table.create(row, ttl, claims, now)
            return None
        for last in (False, True):
            takeover = self._takeover(replace, claims, task.id, now)
            try:
                self.table.create(row, ttl, claims, now, takeover)
                return replace if takeover.old is not None else None
            except Conflict as c:
                # The waiting review changed between our read and the write (a planner signed
                # it in that instant): nothing was written. Look once more: signed, it is
                # finished and only gives its claim away.
                if last or takeover.old is None or c.kind != "open" or c.task_id != replace:
                    raise
        raise AssertionError("unreachable")

    def _takeover(self, held_id: str, claims: Claims, new_id: str, now: float) -> Takeover:
        """What taking the claim from ``held_id`` means right now (see ``create``). Raises
        ``Conflict("open")`` if that review is running."""
        held = self._row(held_id)            # reading it fails a stalled one, as any read does
        if held is not None and held.state in UNATTENDED:
            raise Conflict("open", held_id)
        if held is None or held.state != WAITING or held.lock != claims.open:
            return Takeover(holder=held_id)
        gone = task_from_json(held.body)
        gone.status.CopyFrom(TaskStatus(state=S.TASK_STATE_CANCELED))
        gone.status.message.CopyFrom(Message(
            role=Role.ROLE_AGENT, message_id=str(uuid.uuid4()), task_id=gone.id,
            context_id=gone.context_id, parts=[Part(text=REPLACED)]))
        gone.status.timestamp.FromDatetime(datetime.fromtimestamp(now, UTC))
        gone.metadata.update({"replacedBy": new_id})
        return Takeover(holder=held_id, old=held, body=task_to_json(gone), updated=stamp(now))

    def _write(self, row: Row, task: Task) -> bool:
        if not may_move(S.Value(row.state), task.status.state):
            return False
        try:
            self.table.write(row, task_to_json(task), name(task.status.state), stamp(self.clock()),
                             close_lock=task.status.state in TERMINAL)
        except Stale:
            return False
        return True

    def move(self, task: Task) -> bool:
        """Write ``task`` over the stored one if its state may follow the stored state.
        False (nothing written) if the task is gone, finished, or changed meanwhile."""
        row = self._row(task.id)
        return row is not None and self._write(row, task)

    def change(self, task_id: str, edit: Callable[[Task], Task | None]) -> Task | None:
        """Read the task, let ``edit`` build its next version from exactly that read, and write
        it only if nobody wrote in between. Returns the task as stored now; None (nothing
        written) if the task is gone, ``edit`` declined, the state may not follow, or the write
        lost the race. ``edit`` gets its own copy and decides from it alone."""
        row = self._row(task_id)
        if row is None:
            return None
        new = edit(task_from_json(row.body))
        if new is None or new.id != task_id or not self._write(row, new):
            return None
        return new

    def holder(self, kind: str, key: str) -> str | None:
        return self.table.holder(kind, key)

    # the SDK's TaskStore
    async def save(self, task: Task, context: ServerCallContext | None = None) -> None:
        if self._row(task.id) is None:
            try:
                self.create(task)
            except Conflict:
                raise ConcurrentTaskModificationError(task.id) from None
            return
        if not self.move(task):
            # The SDK's own answer to a lost race: it re-reads the task and, if it is
            # finished, returns that instead of overwriting it.
            raise ConcurrentTaskModificationError(task.id)

    async def get(self, task_id: str, context: ServerCallContext | None = None) -> Task | None:
        return self.load(task_id)

    async def list(self, params: ListTasksRequest,
                   context: ServerCallContext | None = None) -> ListTasksResponse:
        """Newest first. Filters: context, state, status time; ``page_token`` is opaque."""
        entries = self.table.index(self.clock())
        if params.context_id:
            entries = [e for e in entries if e.ctx == params.context_id]
        if params.status:
            entries = [e for e in entries if e.state == name(params.status)]
        if params.HasField("status_timestamp_after"):
            after = stamp(params.status_timestamp_after.ToDatetime(UTC).timestamp())
            entries = [e for e in entries if e.updated >= after]
        total = len(entries)
        if params.page_token:
            try:
                cursor = base64.urlsafe_b64decode(params.page_token.encode()).decode()
            except ValueError:
                cursor = ""
            entries = [e for e in entries if e.sk < cursor]
        size = params.page_size if params.HasField("page_size") else DEFAULT_PAGE
        page, more = entries[:size], len(entries) > size
        tasks = [t for t in (self.load(e.task_id) for e in page) if t is not None]
        token = base64.urlsafe_b64encode(page[-1].sk.encode()).decode() if more and page else ""
        return ListTasksResponse(tasks=tasks, total_size=total, page_size=size,
                                 next_page_token=token)

    async def delete(self, task_id: str, context: ServerCallContext | None = None) -> None:
        raise NotImplementedError("reviews are never deleted by a caller; they expire by TTL")
