"""What the API does itself when the state machine does not (ADR-0049).

    wake(bench, job)          # after a decision: wake the job, or finish it here
    settle(bench, job)        # when somebody opens it: end what waits for nothing any more
    settle_some(bench, jobs)  # when somebody opens a list: a little of the same

A job that waits is woken through Step Functions. That can fail: the execution was stopped by an
operator, the state machine is gone, or the service did not answer. The decision is already kept, so
nothing is lost, but nobody would act on it. Then this process runs the job's last steps itself: the
same ``steps.run_step``, with the same rules and the same guarantees. If the execution wakes later
after all, its steps find the job ended and change nothing.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from time import monotonic

from agentic_reporting.long_investigation.bench import Bench
from agentic_reporting.long_investigation.records import Job, seconds_of
from agentic_reporting.long_investigation.steps import run_step

LOG = logging.getLogger(__name__)
WOKEN_SECONDS = 600            # a woken job is done long before this
LIST_SECONDS = 2               # what a list may spend on the jobs in it; one call can still take longer
LATE_SECONDS = 3600            # Step Functions ends the wait itself; this long after it, it did not


def wake(bench: Bench, job: Job) -> None:
    """Wake the job that waits; when nothing wakes, do its last steps here."""
    if not wakes(bench, job, bench.records.token(job)):
        finish(bench, job)


def wakes(bench: Bench, job: Job, token: str | None) -> bool:
    """Answer the task token. False: nothing waits with it, or the service did not say yes."""
    try:
        return token is not None and bench.states.answer(token, job)
    except Exception as e:  # noqa: BLE001  whatever the service said: the caller goes on without it
        LOG.warning("long investigation %s could not be woken: %s", job.id, type(e).__name__)
        return False


def finish(bench: Bench, job: Job, *, expired: bool = False, keep: bool = True) -> bool:
    """The last steps. What a person said is kept already, so a service that is down fails nobody's
    request here: the job stays as it is, the answer is False, and the next look tries again.
    ``keep`` False leaves the past case owed."""
    try:
        out = run_step(bench, {"step": "finish", "job": job.id, "owner": job.owner, "expired": expired})
    except Exception as e:  # noqa: BLE001  whatever did not answer
        LOG.warning("long investigation %s is not finished yet: %s", job.id, type(e).__name__)
        return False
    if out["go"] == "keep" and keep:
        _keep(bench, job)
    return True


def _keep(bench: Bench, job: Job) -> None:
    """Keep the past case. The approval stands without it; the next look at the job tries again."""
    try:
        run_step(bench, {"step": "keep", "job": job.id, "owner": job.owner})
    except Exception as e:  # noqa: BLE001  the case is still owed (``Records.case_is_due``)
        LOG.warning("the past case of %s is not kept yet: %s", job.id, type(e).__name__)


def settle_some(bench: Bench, jobs: Iterable[Job]) -> None:
    """``settle`` for a list. It may not hang on a service that is slow or down: it stops at the first
    failure and after ``LIST_SECONDS``, and it leaves an owed past case to the view of that job."""
    started = monotonic()
    for job in jobs:
        if monotonic() - started > LIST_SECONDS or not settle(bench, job, keep=False):
            return


def settle(bench: Bench, job: Job, *, keep: bool = True) -> bool:
    """End a job that waits for something that will not come: a decision that never woke it, or an
    end of the wait that Step Functions did not see. Keep a case that is still owed, if ``keep``.
    False: the job should have ended, and something did not answer."""
    progress, now = bench.records.progress(job), bench.clock()
    quiet = now > seconds_of(progress["updated_at"]) + WOKEN_SECONDS
    if progress["status"] == "waiting":
        said = bench.records.said(job)
        late = now > seconds_of(progress["waits_until"]) + LATE_SECONDS
        if late or (said is not None and now > seconds_of(said["at"]) + WOKEN_SECONDS):
            return finish(bench, job, expired=late, keep=keep)
    elif keep and quiet and progress["status"] == "approved" and bench.records.case_is_due(job):
        _keep(bench, job)
    return True
