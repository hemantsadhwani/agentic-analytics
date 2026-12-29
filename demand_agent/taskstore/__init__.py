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

from demand_agent.taskstore.dynamo import DynamoTable
from demand_agent.taskstore.sqlite import SqliteTable
from demand_agent.taskstore.states import (
    REPLACED,
    STALE_SECONDS,
    STALLED,
    TERMINAL,
    message_key,
    stamp,
    task_to_json,
)
from demand_agent.taskstore.store import ReviewStore
from demand_agent.taskstore.table import Claims, Conflict, Row

__all__ = [
    "Claims", "Conflict", "DynamoTable", "REPLACED", "ReviewStore", "Row", "STALE_SECONDS", "STALLED",
    "SqliteTable", "TERMINAL", "message_key", "stamp", "task_to_json",
]
