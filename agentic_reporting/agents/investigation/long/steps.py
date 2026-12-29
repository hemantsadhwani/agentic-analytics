"""The steps of a long investigation. Each is one short worker; none remembers anything.

    run_step(bench, {"step": "test", "job": "...", "owner": "...", "round": 2, "task": "t5"})

    start      the job's own copy of the data, and the similar past cases: fixed for the whole job
    choose     the possible causes to look up next (``choose``)
    test       ONE of them, by the quick investigation's own agents; up to four run at once
    check      every finding of the round against its own rows, by the same code checker
    save       what is new, what is spent, and whether to go on
    write      the answer, by the same writer, checked again as a whole; the job is done
    keep       where the change sat becomes a past case; on its own, so it can fail without the answer
    fail       the job could not go on

``rounds`` does the first five, ``answer`` the others. The order is not here: the state machine holds it
(``infra/modules/app/long_investigation.asl.json.tftpl``). Every step up to ``write`` first asks
``_admitted``: does the job still run, was it told to stop, may the person still read the data, is the
product not paused, and does a metric still mean the same? A "no" ends the job there. Every step can run
twice: its result is kept once (``ledger``), and what it writes besides is the same write again.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agentic_reporting.agents.investigation.long import answer, rounds
from agentic_reporting.agents.investigation.long.access import may_read, narrowest
from agentic_reporting.agents.investigation.long.bench import Bench, NothingToExplain
from agentic_reporting.agents.investigation.long.data import changed, version_of
from agentic_reporting.agents.investigation.long.records import ENDED, Job
from agentic_reporting.agents.investigation.long.step import Step, Stopped
from agentic_reporting.data.doc_search import EVERYONE

RIGHTS_LOST = "You may no longer read the data this investigation uses, so it was stopped."
PAUSED = "The product was paused by its owner, so this was stopped."
STEPS: dict[str, Callable[[Step, int, dict[str, Any]], dict[str, Any]]] = {
    "start": rounds.start, "choose": rounds.choose, "test": rounds.test, "check": rounds.check,
    "save": rounds.save, "write": answer.write}


def run_step(bench: Bench, event: dict[str, Any]) -> dict[str, Any]:
    """Do one step. Returns ids and one word, ``go``, for the state machine's choices."""
    name, number = event["step"], int(event.get("round", 0))
    where = {"job": event["job"], "owner": event["owner"], "round": number}
    job = bench.records.job(event["owner"], event["job"])
    if job is None:                                 # deleted: nothing to work on, nobody to tell
        return {**where, "go": "stop"}
    if name == "fail":
        return {**where, "go": answer.fail(bench, job, event)}
    if name == "keep":
        return {**where, "go": answer.keep(bench, job)}
    try:
        step = _admitted(bench, job)
        out = _over(bench, job, name) if step is None else STEPS[name](step, number, event)
    except (Stopped, NothingToExplain) as stop:
        bench.records.end(job, "stopped", str(stop))
        out = {"go": "stop"}
    return {**where, **out}


def _over(bench: Bench, job: Job, name: str) -> dict[str, Any]:
    """The job had ended before this step. A ``write`` whose first reply was lost still says that a past
    case is owed."""
    return {"go": "keep" if name == "write" and bench.records.case_is_due(job) else "stop"}


def _admitted(bench: Bench, job: Job) -> Step | None:
    """The questions a step asks first. None: the job is over."""
    progress = bench.records.progress(job)
    if progress["status"] in ENDED:
        return None
    if bench.records.told_to_stop(job):
        bench.records.end(job, "cancelled", "You stopped it.")
        return None
    if bench.paused:
        raise Stopped(PAUSED)
    groups = bench.directory.groups(job.person)
    readers = narrowest(job.readers, bench.data_readers(), progress.get("readers", [EVERYONE]))
    if groups is None or not may_read(readers, groups):
        raise Stopped(RIGHTS_LOST)
    return Step(_on_its_own_data(bench, job), job, groups)


def _on_its_own_data(bench: Bench, job: Job) -> Bench:
    """The bench on the data the job began with, whatever came since. Before ``start``: today's."""
    started = bench.ledger.read(job, "start")
    if started is None:
        return bench
    version = started.out["version"]
    if different := changed(version, version_of(bench.investigator)):
        raise Stopped(f"A new release changed {' and '.join(different)} while this ran, so it was "
                      "stopped: one answer never mixes two meanings. Start it again.")
    return bench.on(job, version)
