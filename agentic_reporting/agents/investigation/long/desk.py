"""The desk: where a signed-in person starts a long investigation, looks at it, and stops it.

    desk.start(caller, "Why did total sales fall in December 2013?")   # -> LongJob, or Refused
    desk.view(caller, job_id)                 # yours only
    desk.cancel(caller, job_id)
    desk.case(caller, case_id)

Who asks comes from the verified token; what they may do comes from the sign-in service: asked
again for each start and cancel, and at most 30 seconds old for a look (``access.Recent``). Another
person's job and a made-up id give the same ``NotFound``.

Nobody approves an answer. An investigation only reads data and changes nothing, and code has checked
every number of it. What is published, a report, has its own approval (``approval``).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from agentic_reporting.agents.investigation.gate import Gate
from agentic_reporting.agents.investigation.long.access import Directory, Person, Recent, may_read, narrowest
from agentic_reporting.agents.investigation.long.cases import Case, Cases
from agentic_reporting.agents.investigation.long.ledger import Ledger
from agentic_reporting.agents.investigation.long.records import ENDED, Job, Records, iso, new_id, seconds_of
from agentic_reporting.agents.investigation.long.rules import LongRules, data_readers
from agentic_reporting.agents.investigation.long.views import (
    LongAnswer,
    LongJob,
    LongJobs,
    LongTask,
    PastCase,
    PastCases,
)
from agentic_reporting.core.chat_limits import KIND as DAY_KIND
from agentic_reporting.core.chat_limits import Limits
from agentic_reporting.core.identity import User, owner_of
from agentic_reporting.core.store.base import AddOptions
from agentic_reporting.data.doc_search import EVERYONE

# No progress for this long: the job is taken for dead. A step that is killed at its time limit on all
# five tries takes about 28 minutes, one that meets an outage about 7. Should a slower one still come
# back after its owner started a new job, it finds its own job ended and stops.
STALLED_SECONDS = 3600
STALLED = "It stopped and never came back. You can start it again."


class NotFound(LookupError):
    """No such thing for this person: the same for hidden, foreign, deleted and made-up ids."""


class Refused(Exception):  # noqa: N818  (what happened, not an error)
    """The person cannot have this now, and why, in words. ``status`` is the HTTP code."""

    def __init__(self, status: int, error: str, message: str, *,
                 options: list[dict[str, str]] | None = None, job: str | None = None) -> None:
        super().__init__(message)
        self.status, self.error, self.message = status, error, message
        self.options, self.job = options or [], job


@dataclass(frozen=True)
class Caller:
    """Who asks: the user of the verified token, and the name the sign-in service knows."""
    user: User
    username: str

    @property
    def owner(self) -> str:
        return owner_of(self.user)

    @property
    def person(self) -> Person:
        return Person(self.user.user_id, self.username)


class ReadQuestion(Protocol):
    """Reads a question by code (``question.read``): the gate's scope and periods, or ``Refused``."""

    def __call__(self, question: str, metric: str | None) -> tuple[str, Gate]: ...


@dataclass
class Desk:
    records: Records
    ledger: Ledger
    directory: Directory
    states: Any                                       # ``core.step_functions.StepFunctions``
    rules: LongRules
    cases: Cases | None = None
    limits: Limits = field(default_factory=Limits.from_env)
    data_readers: Callable[[], list[str]] = data_readers
    clock: Callable[[], float] = field(default=time.time)

    def __post_init__(self) -> None:
        self.recent = Recent(self.directory, self.clock)

    # --- start ------------------------------------------------------------------------------------

    def start(self, caller: Caller, question: str, metric: str | None, read: ReadQuestion) -> LongJob:
        """A new job for ``caller``, launched. One runs at a time for each person."""
        groups = self._groups(caller)
        if not may_read(self.data_readers(), groups):
            raise Refused(403, "forbidden", "You may not read the sales data.")
        self._free_or_refuse(caller.owner)
        question, gate = read(question, metric)
        assert gate.scope is not None and gate.periods is not None          # ``read`` refuses others
        now = self.clock()
        job = Job(id=new_id(now), owner=caller.owner, user_id=caller.user.user_id,
                  username=caller.username, name=caller.user.name, question=question, scope=gate.scope,
                  periods=gate.periods, understood=gate.understood, named_cuts=gate.named_cuts,
                  readers=self.data_readers(), usd=self.rules.usd, model_calls=self.rules.model_calls,
                  asked_at=iso(now))
        self.records.create(job)
        if not self.records.lock(job):                 # another start of this person won just now
            self.records.discard(job)
            self._free_or_refuse(caller.owner)
            raise Refused(409, "busy", "Another investigation of yours just started or ended. "
                                       "Look again in a moment.")
        self._count_today(job)
        self._launch(job)
        return self._shown(groups, job)

    def _free_or_refuse(self, owner: str) -> None:
        """Pass when nothing of this person runs. A job that was kept but never started is started
        now; one that died without a word is closed."""
        job_id = self.records.locked_by(owner)
        job = self.records.job(owner, job_id) if job_id else None
        if job is None:
            return
        progress = self.records.progress(job)
        if progress["status"] in ENDED:
            self.records.unlock(job)
            return
        if self._stalled(progress):
            self.records.end(job, "failed", STALLED)
            return
        if progress["status"] == "queued":
            self._launch(job)
        raise Refused(409, "one_at_a_time", "One long investigation of yours is still running. "
                      "Wait for it, or stop it.", job=job.id)

    def _count_today(self, job: Job) -> None:
        """Count the job on the person's day. Over a limit: the job never existed."""
        day = job.asked_at[:10]
        budget = self.ledger.budget
        if budget is not None and not budget.under_cap():
            why = "Today's budget for everybody together is used up. It resets at 00:00 UTC."
        elif self.records.store.add(
                job.owner, DAY_KIND, day, {"long_jobs": 1},
                AddOptions(limits={"long_jobs": self.rules.jobs_per_day, "usd": self.limits.usd_per_day},
                           expires_at=int(self.clock()) + 3 * 86400)) is None:
            why = (f"You have reached today's limit: {self.rules.jobs_per_day} long investigations, or "
                   f"${self.limits.usd_per_day:.2f} in all. It resets at 00:00 UTC.")
        else:
            return
        self.records.unlock(job)
        self.records.discard(job)
        raise Refused(429, "limit", why)

    def _launch(self, job: Job) -> None:
        """Start the execution. Its name is the job's id, so a second try starts nothing twice.
        Its input holds ids only: the rest is read from the store."""
        try:
            self.states.start(job.id, {"job": job.id, "owner": job.owner})
        except Exception as e:  # noqa: BLE001  whatever the service said: the job is kept, not lost
            raise Refused(502, "not_started", "The investigation is kept, but could not be started "
                          "just now. Start it again in a minute.", job=job.id) from e

    # --- look -------------------------------------------------------------------------------------

    def _groups(self, caller: Caller, *, looks: bool = False) -> frozenset[str]:
        """The caller's groups now, or a few seconds old for somebody who only ``looks``. Somebody the
        sign-in service no longer knows sees nothing."""
        groups = self.recent.groups(caller.person) if looks else self.recent.now(caller.person)
        if groups is None:
            raise NotFound(caller.user.user_id)
        return groups

    def _stalled(self, progress: dict[str, Any]) -> bool:
        return (progress["status"] in ("queued", "running")
                and self.clock() - seconds_of(progress["updated_at"]) > STALLED_SECONDS)

    def _readers(self, job: Job) -> list[str]:
        """Who may read this job's findings now: its data's readers, and its answer's sources'."""
        return narrowest(job.readers, self.data_readers(),
                         self.records.progress(job).get("readers", [EVERYONE]))

    def view(self, caller: Caller, job_id: str) -> LongJob:
        return self._shown(self._groups(caller, looks=True), self._own(caller, job_id))

    def _own(self, caller: Caller, job_id: str) -> Job:
        job = self.records.job(caller.owner, job_id)
        if job is None:
            raise NotFound(job_id)
        return job

    def list(self, caller: Caller) -> LongJobs:
        groups = self._groups(caller, looks=True)
        return LongJobs(jobs=[self._shown(groups, job, short=True)
                              for job in self.records.jobs(caller.owner)])

    def _shown(self, groups: frozenset[str], job: Job, short: bool = False) -> LongJob:
        """The job for this person now. Without the right to its data: that it exists, nothing found."""
        progress = self.records.progress(job)
        if self._stalled(progress):
            progress = {**progress, "status": "failed", "why": STALLED}
        readable = may_read(self._readers(job), groups)
        return LongJob(
            id=job.id, question=job.question, understood=job.understood, status=progress["status"],
            doing=progress.get("doing", ""), round=progress["round"], why=progress.get("why", ""),
            rounds_ended=progress.get("rounds_ended", ""),
            asked_at=job.asked_at, updated_at=progress["updated_at"],
            spent_usd=progress.get("spent_usd", 0.0), budget_usd=job.usd,
            model_calls=progress.get("model_calls", 0),
            stopping=progress["status"] == "running" and self.records.told_to_stop(job),
            tasks=self._tasks(job, progress["round"]) if readable and not short else [],
            answer=self._answer(job, groups) if readable and not short
            and progress["status"] == "done" else None)

    def _tasks(self, job: Job, rounds: int) -> list[LongTask]:
        """Every task chosen so far. Read from the kept steps, so it is there after a crash too."""
        out: list[LongTask] = []
        for number in range(1, rounds + 1):
            chosen, checked = (self.ledger.read(job, f"{name}.{number}") for name in ("choose", "check"))
            ended = {r["task_id"]: r for r in checked.out["results"]} if checked else {}
            for task in chosen.out["tasks"] if chosen else []:
                result = ended.get(task["id"]) or {"status": "waiting", "note": ""}
                status = task["status"] if task["status"] == "skipped" else result["status"]
                out.append(LongTask(id=task["id"], label=_agent_label(task["agent"]), ask=task["ask"],
                                    round=number, status=status, note=task["note"] or result["note"]))
        return out

    def _answer(self, job: Job, groups: frozenset[str]) -> LongAnswer | None:
        written = self.ledger.read(job, "write")
        if written is None:
            return None
        out = written.out
        similar = [used for used in out["similar"]
                   if self.cases is not None and self.cases.read(used["id"], groups) is not None]
        return LongAnswer(text=out["text"], data_as_of=out["data_as_of"], similar=similar,
                          investigation=out["investigation"])

    # --- stop -------------------------------------------------------------------------------------

    def cancel(self, caller: Caller, job_id: str) -> LongJob:
        """Stop your own job. It ends at its next step; one that never started ends now."""
        groups, job = self._groups(caller), self._own(caller, job_id)
        status = self.records.progress(job)["status"]
        if status not in ENDED:
            self.records.stop(job)
            if status == "queued":
                self.records.end(job, "cancelled", "You stopped it.")
        return self._shown(groups, job)

    # --- past cases -------------------------------------------------------------------------------

    def case(self, caller: Caller, case_id: str) -> PastCase:
        found = self.cases.read(case_id, self._groups(caller, looks=True)) if self.cases else None
        if found is None:
            raise NotFound(case_id)
        return _case_view(caller, found)

    def my_cases(self, caller: Caller) -> PastCases:
        if self.cases is None:
            return PastCases()
        groups = self._groups(caller, looks=True)
        found = [self.cases.read(case_id, groups) for case_id in self.cases.mine(caller.owner)]
        return PastCases(cases=[_case_view(caller, case) for case in found if case is not None])

    def delete_case(self, caller: Caller, case_id: str) -> None:
        """Delete your own case, even one you may no longer read."""
        if self.cases is None or not self.cases.is_mine(caller.owner, case_id):
            raise NotFound(case_id)
        self.cases.delete_own(case_id, caller.owner)


def _agent_label(agent: str) -> str:
    from agentic_reporting.agents.investigation.wire import AGENT_LABEL
    return AGENT_LABEL[agent]


def _case_view(caller: Caller, case: Case) -> PastCase:
    return PastCase(id=case.id, question=case.question, metric=case.metric_label, filters=case.filters,
                    periods=case.periods, direction=case.direction, place=case.place.words(),
                    found_at=case.found_at, expires_at=case.expires_at, mine=case.owner == caller.owner)
