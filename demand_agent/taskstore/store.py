"""``ReviewStore``: the rules of a review, over either table. The A2A SDK reads and writes through it."""

from __future__ import annotations

import base64
import contextlib
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from a2a.server.cluster.task_store import ConcurrentTaskModificationError
from a2a.server.context import ServerCallContext
from a2a.server.tasks import TaskStore
from a2a.types import ListTasksRequest, ListTasksResponse, Message, Part, Role, Task, TaskStatus

from demand_agent.taskstore.states import (
    REPLACED,
    STALE_SECONDS,
    STALLED,
    TERMINAL,
    UNATTENDED,
    WAITING,
    S,
    may_move,
    name,
    stamp,
    task_from_json,
    task_to_json,
)
from demand_agent.taskstore.table import TTL_DAYS, Claims, Conflict, Row, Stale, Table, Takeover

DEFAULT_PAGE = 50


def _end(task: Task, state: Any, text: str, at: float) -> None:
    """Give a task its last status: the state, one sentence that says why, and the time."""
    task.status.CopyFrom(TaskStatus(state=state))
    task.status.message.CopyFrom(Message(
        role=Role.ROLE_AGENT, message_id=str(uuid.uuid4()), task_id=task.id,
        context_id=task.context_id, parts=[Part(text=text)]))
    task.status.timestamp.FromDatetime(datetime.fromtimestamp(at, UTC))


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
        _end(task, S.TASK_STATE_FAILED, STALLED, now)
        with contextlib.suppress(Stale):    # the worker wrote just now: its write stands
            self.table.write(row, task_to_json(task), name(S.TASK_STATE_FAILED), stamp(now),
                             close_lock=True)
        return self.table.read(task_id)

    # synchronous: the worker, the door, the executor's own writes
    def load(self, task_id: str) -> Task | None:
        """The task as stored now, or None."""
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
        _end(gone, S.TASK_STATE_CANCELED, REPLACED, now)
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
        """The task that holds a claim (``msg`` or ``open``), or None."""
        return self.table.holder(kind, key)

    # the SDK's TaskStore
    async def save(self, task: Task, context: ServerCallContext | None = None) -> None:
        """Store a new task, or move the stored one forward."""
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
        """The task as stored now, or None."""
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
        """Always refused: a review is a record."""
        raise NotImplementedError("reviews are never deleted by a caller; they expire by TTL")
