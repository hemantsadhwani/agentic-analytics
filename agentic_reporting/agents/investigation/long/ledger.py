"""Each step's result, kept once under its own id, and its dollars, counted once.

    saved = ledger.once(job, "test.2.t5", work)      # work() runs only when no result is kept

A step can run again: its worker died, or Step Functions tried twice. The first result kept is the
result; a second worker that finished later reads the first one's. The dollars are charged after
the result is kept, with the step's id as a mark in the same write as the dollars
(``day_budget.spend_once``, and a limited counter in the state store). So a repeat charges what a
dead worker did not, and never charges twice. An attempt that ended without keeping its result is
charged by itself (``charge_lost``): the next attempt pays the models again. What a worker spent before
it died is not in the books: nobody can know it.

A result above ``INLINE_BYTES`` goes to the blob store (S3), under its own hash, and the record
points at it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, NamedTuple, Protocol

from agentic_reporting.agents.investigation.long.records import iso, seconds_of
from agentic_reporting.core.chat_limits import KIND as DAY_KIND
from agentic_reporting.core.day_budget import step_mark
from agentic_reporting.core.store.base import AddOptions, PutOptions, StateStore

LOG = logging.getLogger(__name__)
STEP = "long_step"
INLINE_BYTES = 200_000          # a DynamoDB item holds 400 KB, the key and the rest included
BLOB_FOLDER = "long"


class Job(Protocol):
    """Whatever has steps: a long investigation, or a case of the control tower."""
    @property
    def id(self) -> str: ...

    @property
    def owner(self) -> str: ...


class DayBook(NamedTuple):
    """Where the dollars of a day are counted: an owner's counter of one kind."""
    owner: str
    kind: str


def own_day(job: Job) -> DayBook:
    """The day of the job's owner, together with what they spend in the chat."""
    return DayBook(job.owner, DAY_KIND)


@dataclass(frozen=True)
class Done:
    """What a step produced and what it spent on models."""
    out: dict[str, Any]
    usd: float = 0.0
    calls: int = 0


@dataclass
class Ledger:
    store: StateStore
    blobs: Any
    budget: Any = None                      # day_budget: the one dollar cap everybody shares, or none
    keep_days: int = 90
    clock: Callable[[], float] = field(default=time.time)
    inline_bytes: int = INLINE_BYTES
    book_of: Callable[[Job], DayBook] = own_day         # whose day pays for a job

    def once(self, job: Job, step: str, work: Callable[[], Done]) -> Done:
        """The step's kept result; ``work`` makes it when there is none."""
        record = self._record(job, step)
        if record is None:
            done = work()
            try:
                record = self._keep(job, step, done)
            except Exception:
                self.charge_lost(job, done)
                raise
        self._charge(job, step, record)
        return self._done(record)

    def read(self, job: Job, step: str) -> Done | None:
        record = self._record(job, step)
        return None if record is None else self._done(record)

    def has(self, job: Job, step: str) -> bool:
        return self._record(job, step) is not None

    def _key(self, job: Job, step: str) -> str:
        return f"{job.id}.{step}"

    def _record(self, job: Job, step: str) -> dict[str, Any] | None:
        return self.store.get(job.owner, STEP, self._key(job, step))

    def _done(self, record: dict[str, Any]) -> Done:
        out = record.get("out")
        if out is None:
            data = self.blobs.get(record["blob"])
            if data is None:
                raise RuntimeError("a kept step points at a file that is gone")
            out = json.loads(data)
        return Done(out, record["usd"], record["calls"])

    def _keep(self, job: Job, step: str, done: Done) -> dict[str, Any]:
        """Keep ``done`` if nothing is kept; returns the record that is."""
        record: dict[str, Any] = {"at": iso(self.clock()), "usd": done.usd, "calls": done.calls}
        text = json.dumps(done.out, ensure_ascii=False, sort_keys=True).encode("utf-8")
        if len(text) > self.inline_bytes:
            name = f"{BLOB_FOLDER}/{job.id}/{step}-{hashlib.sha256(text).hexdigest()[:12]}.json"
            self.blobs.put(name, text, "application/json")
            record["blob"] = name
        else:
            record["out"] = json.loads(text)        # as every later reader will see it
        options = PutOptions(create_only=True, expires_at=int(self.clock()) + self.keep_days * 86400)
        if self.store.put(job.owner, STEP, self._key(job, step), record, options):
            return record
        return self._record(job, step) or record

    def charge_lost(self, job: Job, done: Done) -> None:
        """The dollars of an attempt whose result is lost, on both books. It is no part of the job's own
        figure. The books may be down too: that must not hide why the result was lost."""
        if done.usd <= 0:
            return
        day = iso(self.clock())[:10]
        expires = int(seconds_of(f"{day}T00:00:00+00:00")) + 3 * 86400
        book = self.book_of(job)
        for charge in (lambda: self.store.add(book.owner, book.kind, day, {"usd": done.usd},
                                              AddOptions(expires_at=expires)),
                       lambda: self.budget is not None and self.budget.spend(done.usd)):
            try:
                charge()
            except Exception as e:  # noqa: BLE001  whatever did not answer
                LOG.warning("$%.6f of %s is in no book: %s", done.usd, job.id, type(e).__name__)

    def _charge(self, job: Job, step: str, record: dict[str, Any]) -> None:
        """The day that pays and everybody's day, each once, on the day the result was kept."""
        if record["usd"] <= 0:
            return
        day, mark = record["at"][:10], step_mark(self._key(job, step))
        expires = int(seconds_of(f"{day}T00:00:00+00:00")) + 3 * 86400
        book = self.book_of(job)
        self.store.add(book.owner, book.kind, day, {"usd": record["usd"], mark: 1},
                       AddOptions(limits={mark: 1}, expires_at=expires))
        if self.budget is not None:
            self.budget.spend_once(self._key(job, step), record["usd"], day)
