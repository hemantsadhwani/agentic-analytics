"""What is stored about a long investigation, and who may write what.

    owner u:<person>   long_job       the job as it was asked: never changed
                       long_progress  where it is: only ever moves forward
                       long_said      cancel, approve, reject or expired: the FIRST one wins
                       long_token     how to wake the job that waits
                       long_step      one step's result (``ledger``)
                       long_keep      approved, and a past case is owed; ``done`` once it is settled
                       long_lock      the person's one running job
    owner org          long_waiting   jobs that wait NOW, so an approver can find them
                       long_waited    whose job an id is, for who may open it later

**Who writes the progress.** The steps do, and the API does too when it ends a job itself (a cancel,
a job that died, a wake-up that failed). So every write of it is conditional: each place in a job has
a number (``rank``), the store refuses a number that is not higher than the one it holds, and an end
has the highest. A step that comes late, or that read the progress long ago, changes nothing.

``said`` is one create-only write, which settles an approve and a cancel that arrive together.

Everything is deleted ``keep_days`` after it was written.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agentic_reporting.investigate.gate import Gate
from agentic_reporting.investigate.plan import PeriodPair, Scope
from agentic_reporting.long_investigation.access import Person
from agentic_reporting.long_investigation.forget import JOB
from agentic_reporting.long_investigation.rules import LongRules
from agentic_reporting.store.base import ORG, PutOptions, StateStore

PROGRESS, SAID = "long_progress", "long_said"
TOKEN, LOCK, WAITING, WAITED = "long_token", "long_lock", "long_waiting", "long_waited"
KEEP = "long_keep"
RUNNING_KEY = "running"
ENDED = frozenset({"approved", "rejected", "cancelled", "expired", "stopped", "failed"})
LOCK_MARGIN = 2 * 3600          # a lock outlives the longest job by this, then frees itself
LISTED = 20
AT_THE_WAIT, AT_THE_END = 1_000_000, 1_000_001          # after every round (``rank``)
CHOSEN, CHECKED, SAVED, WRITTEN = 1, 2, 3, 4            # the places in a round


def rank(number: int, place: int = 0) -> int:
    """The number of one place in one round: it rises as a job goes on."""
    return 10 * number + place


def iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="seconds")


def seconds_of(text: str) -> float:
    return datetime.fromisoformat(text).timestamp()


class Job(BaseModel):
    """The job as it was asked. ``readers``: who could read the sales data when it started."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    owner: str
    user_id: str
    username: str
    name: str = ""
    question: str
    scope: Scope
    periods: PeriodPair
    understood: list[str] = Field(default_factory=list)
    named_cuts: list[str] = Field(default_factory=list)
    readers: list[str]
    usd: float
    model_calls: int
    asked_at: str

    @property
    def person(self) -> Person:
        return Person(self.user_id, self.username)

    @property
    def gate(self) -> Gate:
        """The question as code read it, for ``investigator.prepare``."""
        return Gate("investigate", scope=self.scope, periods=self.periods, understood=self.understood,
                    named_cuts=self.named_cuts)

    def body(self) -> dict[str, Any]:
        """As stored: without ``additive``, which the scope works out by itself."""
        return self.model_dump(exclude={"scope": {"additive"}})


def new_id(now: float) -> str:
    """Sorts by time. Letters, digits and ``-`` only: it is also the execution's name."""
    return f"long-{datetime.fromtimestamp(now, UTC):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:12]}"


class Records:
    def __init__(self, store: StateStore, rules: LongRules, clock: Callable[[], float] = time.time) -> None:
        self.store, self.rules, self.clock = store, rules, clock

    def _options(self, *, create_only: bool = False) -> PutOptions:
        return PutOptions(create_only=create_only,
                          expires_at=int(self.clock()) + self.rules.keep_days * 86400)

    # --- the job -------------------------------------------------------------------------------

    def create(self, job: Job) -> None:
        self.store.put(job.owner, JOB, job.id, job.body(), self._options(create_only=True))

    def job(self, owner: str, job_id: str) -> Job | None:
        """The job under this owner, or None. A bad id is simply not found."""
        try:
            body = self.store.get(owner, JOB, job_id)
        except ValueError:
            return None
        return None if body is None else Job.model_validate(body)

    def jobs(self, owner: str) -> list[Job]:
        return [Job.model_validate(body) for _, body in self.store.query(owner, JOB, limit=LISTED)]

    def discard(self, job: Job) -> None:
        """A job that never got the person's lock never existed."""
        self.store.delete(job.owner, JOB, job.id)

    # --- where it is -----------------------------------------------------------------------------

    def progress(self, job: Job) -> dict[str, Any]:
        """Where the job is; ``queued`` until its first step."""
        found = self.store.get(job.owner, PROGRESS, job.id)
        return found or {"status": "queued", "round": 0, "updated_at": job.asked_at}

    def advance(self, job: Job, at: int, **changes: Any) -> dict[str, Any]:
        """Move the progress to the place ``at`` (``rank``), if it is not there or further yet. The
        store decides that in the write itself, so it does not matter how old our own look is."""
        now = self.progress(job)
        if now["status"] in ENDED or at <= now.get("rank", 0):
            return now
        body = {**now, **changes, "rank": at, "updated_at": iso(self.clock())}
        options = replace(self._options(), rising="rank")
        if self.store.put(job.owner, PROGRESS, job.id, body, options):
            return body
        return self.progress(job)

    def end(self, job: Job, status: str, why: str = "") -> dict[str, Any]:
        """The job is over. The status is written last: until then a repeat does all of it again."""
        self.close_waiting(job)
        self.store.delete(job.owner, TOKEN, job.id)
        self.unlock(job)
        return self.advance(job, AT_THE_END, status=status, why=why, ended_at=iso(self.clock()))

    # --- what a person said ------------------------------------------------------------------------

    def said(self, job: Job) -> dict[str, Any] | None:
        return self.store.get(job.owner, SAID, job.id)

    def say(self, job: Job, what: str, by: str = "", name: str = "", note: str = "") -> dict[str, Any]:
        """Keep the first answer; returns the one that counts, which may be an earlier one."""
        body = {"what": what, "by": by, "name": name, "note": note, "at": iso(self.clock())}
        if self.store.put(job.owner, SAID, job.id, body, self._options(create_only=True)):
            return body
        return self.said(job) or body

    # --- waiting for an approver ----------------------------------------------------------------------

    def wait(self, job: Job, token: str, until: str) -> None:
        """The answer is ready. A repeated step brings a new token: the newest one is kept."""
        self.store.put(job.owner, TOKEN, job.id, {"token": token}, self._options())
        for kind in (WAITED, WAITING):
            self.store.put(ORG, kind, job.id, {"owner": job.owner}, self._options())
        now = self.advance(job, AT_THE_WAIT, status="waiting", waits_until=until)
        self.unlock(job)                    # a job that waits runs nothing: the person may start another
        if now["status"] in ENDED:          # it ended while this was written
            self.close_waiting(job)
            self.store.delete(job.owner, TOKEN, job.id)

    def token(self, job: Job) -> str | None:
        return (self.store.get(job.owner, TOKEN, job.id) or {}).get("token")

    def close_waiting(self, job: Job) -> None:
        """Off the approvers' list. ``long_waited`` stays, so who decided it can still open it."""
        self.store.delete(ORG, WAITING, job.id)

    def waiting_owner(self, job_id: str) -> str | None:
        """Whose job this id is, if it ever waited for an approver."""
        try:
            return (self.store.get(ORG, WAITED, job_id) or {}).get("owner")
        except ValueError:
            return None

    def waiting(self) -> list[Job]:
        """The jobs that wait now, the longest wait first: more than 200 show the oldest 200."""
        rows = self.store.query(ORG, WAITING, newest_first=False, limit=200)
        found = [self.job(body["owner"], key) for key, body in rows]
        return [job for job in found if job is not None]

    # --- the past case of an approved job -----------------------------------------------------------------

    def case_is_due(self, job: Job) -> bool:
        """True from the approval until the job's past case is kept (``answer.keep``)."""
        owed = self.store.get(job.owner, KEEP, job.id)
        return owed is not None and not owed["done"]

    def owe_case(self, job: Job) -> None:
        """Once for each job: a second ``finish`` must not bring back a case that was deleted since."""
        self.store.put(job.owner, KEEP, job.id, {"done": False}, self._options(create_only=True))

    def case_settled(self, job: Job) -> None:
        self.store.put(job.owner, KEEP, job.id, {"done": True}, self._options())

    # --- one running job for each person ----------------------------------------------------------------

    def lock(self, job: Job) -> bool:
        """One conditional write, so two starts at the same moment cannot both win."""
        until = int(self.clock() + self.rules.running_hours * 3600 + LOCK_MARGIN)
        return self.store.put(job.owner, LOCK, RUNNING_KEY, {"job": job.id},
                              PutOptions(create_only=True, expires_at=until))

    def locked_by(self, owner: str) -> str | None:
        return (self.store.get(owner, LOCK, RUNNING_KEY) or {}).get("job")

    def unlock(self, job: Job) -> None:
        """Only its own lock: a late step of an old job must not free a newer one."""
        if self.locked_by(job.owner) == job.id:
            self.store.delete(job.owner, LOCK, RUNNING_KEY)
