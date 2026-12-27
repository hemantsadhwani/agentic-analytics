"""The desk: where a signed-in person starts a long investigation, looks at it, and decides.

    desk.start(caller, "Why did total sales fall in December 2013?")   # -> LongJob, or Refused
    desk.view(caller, job_id)                 # yours, or one that waits for an approver
    desk.cancel(caller, job_id)
    desk.decide(caller, job_id, "approve")    # ``approval.check_decision``: the reports' rule
    desk.case(caller, case_id)

Who asks comes from the verified token; what they may do comes from the sign-in service, asked
again on each call (``access``). Another person's job, a made-up id, and a job you may no longer
read all give the same ``NotFound``.

The desk runs no step of a job. It writes what a person said, once, and wakes the job.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from agentic_reporting.approval import NOTE_CHARS, check_decision
from agentic_reporting.chat_limits import KIND as DAY_KIND
from agentic_reporting.chat_limits import Limits
from agentic_reporting.identity import ROLES, User, owner_of
from agentic_reporting.investigate.dims import by_name
from agentic_reporting.investigate.gate import Gate
from agentic_reporting.long_investigation.access import Directory, Person, may_read, narrowest
from agentic_reporting.long_investigation.cases import Case, Cases
from agentic_reporting.long_investigation.ledger import Ledger
from agentic_reporting.long_investigation.records import ENDED, Job, Records, iso, new_id, seconds_of
from agentic_reporting.long_investigation.rules import LongRules, data_readers
from agentic_reporting.long_investigation.views import (
    LongAnswer,
    LongDecision,
    LongJob,
    LongJobs,
    LongTask,
    PastCase,
    PastCases,
)
from agentic_reporting.store.base import AddOptions

STALLED_SECONDS = 3600          # no step takes this long, its retries included
SHOWN_ANSWER = ("waiting", "approved")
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
    states: Any                                       # ``states.StepFunctions``
    rules: LongRules
    cases: Cases | None = None
    limits: Limits = field(default_factory=Limits.from_env)
    data_readers: Callable[[], list[str]] = data_readers
    clock: Callable[[], float] = field(default=time.time)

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
        return self._shown(caller, groups, job)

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
        """Start the execution. Its name is the job's id, so a second try starts nothing twice."""
        try:
            self.states.launch(job)
        except Exception as e:  # noqa: BLE001  whatever the service said: the job is kept, not lost
            raise Refused(502, "not_started", "The investigation is kept, but could not be started "
                          "just now. Start it again in a minute.", job=job.id) from e

    # --- look -------------------------------------------------------------------------------------

    def _groups(self, caller: Caller) -> frozenset[str]:
        """The caller's groups now. Somebody the sign-in service no longer knows sees nothing."""
        groups = self.directory.groups(caller.person)
        if groups is None:
            raise NotFound(caller.user.user_id)
        return groups

    def _stalled(self, progress: dict[str, Any]) -> bool:
        return (progress["status"] in ("queued", "running")
                and self.clock() - seconds_of(progress["updated_at"]) > STALLED_SECONDS)

    def _readers(self, job: Job) -> list[str]:
        """Who may read this job's findings now: its data's readers, and its answer's sources'."""
        written = self.ledger.read(job, "write")
        return narrowest(job.readers, self.data_readers(), written.out["readers"] if written else ["all"])

    def _find(self, caller: Caller, groups: frozenset[str], job_id: str) -> Job:
        """The caller's own job, or one that waited for an approver, for an approver who may read it."""
        own = self.records.job(caller.owner, job_id)
        if own is not None:
            return own
        owner = self.records.waiting_owner(job_id)
        job = self.records.job(owner, job_id) if owner else None
        if job is None or not self._for_approver(groups, job):
            raise NotFound(job_id)
        return job

    def _for_approver(self, groups: frozenset[str], job: Job) -> bool:
        return "approver" in groups and may_read(self._readers(job), groups)

    def view(self, caller: Caller, job_id: str) -> LongJob:
        groups = self._groups(caller)
        return self._shown(caller, groups, self._find(caller, groups, job_id))

    def list(self, caller: Caller) -> LongJobs:
        groups = self._groups(caller)
        waiting = self.records.waiting() if "approver" in groups else []
        others = [job for job in waiting if job.owner != caller.owner and self._for_approver(groups, job)]
        return LongJobs(jobs=[self._shown(caller, groups, job, short=True)
                              for job in self.records.jobs(caller.owner)],
                        to_decide=[self._shown(caller, groups, job, short=True) for job in others])

    def _shown(self, caller: Caller, groups: frozenset[str], job: Job, short: bool = False) -> LongJob:
        """The job for this person now. Without the right to its data: that it exists, nothing found."""
        progress, said = self.records.progress(job), self.records.said(job)
        if self._stalled(progress):
            progress = {**progress, "status": "failed", "why": STALLED}
        readable = may_read(self._readers(job), groups)
        decided = said is not None
        return LongJob(
            id=job.id, question=job.question, understood=job.understood, status=progress["status"],
            doing=progress.get("doing", ""), round=progress["round"], why=progress.get("why", ""),
            rounds_ended=progress.get("rounds_ended", ""),
            asked_at=job.asked_at, updated_at=progress["updated_at"],
            waits_until=progress.get("waits_until"), spent_usd=progress.get("spent_usd", 0.0),
            budget_usd=job.usd, model_calls=progress.get("model_calls", 0),
            mine=job.owner == caller.owner,
            can_decide=(progress["status"] == "waiting" and not decided and readable
                        and self._may_approve(caller, groups, job)),
            decision=LongDecision(**{k: said[k] for k in ("what", "name", "note", "at")}) if said else None,
            tasks=self._tasks(job, progress["round"]) if readable and not short else [],
            answer=self._answer(job, groups) if readable and not short
            and progress["status"] in SHOWN_ANSWER else None)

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

    # --- say --------------------------------------------------------------------------------------

    def cancel(self, caller: Caller, job_id: str) -> LongJob:
        """Stop your own job. It ends at its next step; one that waits or never started ends now."""
        groups = self._groups(caller)
        job = self.records.job(caller.owner, job_id)
        if job is None:
            raise NotFound(job_id)
        status = self.records.progress(job)["status"]
        if status not in ENDED:
            said = self.records.say(job, "cancel", caller.user.user_id, caller.user.name)
            if said["what"] != "cancel":
                raise Refused(409, "decided", "It is already decided.")
            if status in ("queued", "waiting"):
                token = self.records.token(job)
                self.records.end(job, "cancelled", "You stopped it.")
                self._wake(token, job)
        return self._shown(caller, groups, job)

    def _may_approve(self, caller: Caller, groups: frozenset[str], job: Job) -> bool:
        try:
            self._check(caller, groups, job, "approve")
        except PermissionError:
            return False
        return True

    def _check(self, caller: Caller, groups: frozenset[str], job: Job, decision: str) -> None:
        """The reports' own rule, with the roles the person has NOW, not the ones in the token."""
        now = User(caller.user.user_id, roles=groups & ROLES, name=caller.user.name)
        check_decision(now, decision, started_by=job.user_id)

    def decide(self, caller: Caller, job_id: str, decision: str, note: str = "") -> LongJob:
        """Approve or reject a job that waits. The first answer counts; the same one may be sent
        again, which also wakes a job whose first wake-up was lost."""
        groups = self._groups(caller)
        job = self._find(caller, groups, job_id)
        if not may_read(self._readers(job), groups):
            raise NotFound(job_id)
        self._check(caller, groups, job, decision)
        if self.records.progress(job)["status"] != "waiting":
            raise Refused(409, "not_waiting", "This investigation is not waiting for a decision.")
        said = self.records.say(job, decision, caller.user.user_id, caller.user.name,
                                note.strip()[:NOTE_CHARS])
        if said["what"] != decision:
            raise Refused(409, "decided", "It is already decided.")
        self._wake(self.records.token(job), job)
        return self._shown(caller, groups, job)

    def _wake(self, token: str | None, job: Job) -> None:
        if token is not None:
            self.states.answer(token, job)

    # --- past cases -------------------------------------------------------------------------------

    def case(self, caller: Caller, case_id: str) -> PastCase:
        found = self.cases.read(case_id, self._groups(caller)) if self.cases else None
        if found is None:
            raise NotFound(case_id)
        return _case_view(caller, found)

    def my_cases(self, caller: Caller) -> PastCases:
        if self.cases is None:
            return PastCases()
        groups = self._groups(caller)
        found = [self.cases.read(case_id, groups) for case_id in self.cases.mine(caller.owner)]
        return PastCases(cases=[_case_view(caller, case) for case in found if case is not None])

    def delete_case(self, caller: Caller, case_id: str) -> None:
        """Delete your own case, even one you may no longer read."""
        if self.cases is None or not self.cases.is_mine(caller.owner, case_id):
            raise NotFound(case_id)
        self.cases.delete(case_id)


def _agent_label(agent: str) -> str:
    from agentic_reporting.investigate.wire import AGENT_LABEL
    return AGENT_LABEL[agent]


def _case_view(caller: Caller, case: Case) -> PastCase:
    place = f"{case.place.part}, by {by_name(case.place.cut).label}"
    if case.place.within_part:
        place += f", inside {case.place.within_part}"
    return PastCase(id=case.id, question=case.question, metric=case.metric_label, filters=case.filters,
                    periods=case.periods, direction=case.direction, place=place, found_at=case.found_at,
                    expires_at=case.expires_at, mine=case.owner == caller.owner)
