"""The steps of a long investigation. Each is one short worker; none remembers anything.

    run_step(bench, {"step": "test", "job": "...", "owner": "...", "round": 2, "task": "t5"})

    start      the version of the data and the similar past cases, both fixed for the whole job
    choose     the next tasks (``choose``)
    test       ONE task, by the quick investigation's own agents; up to four run at once
    check      every finding of the round against its own rows, by the same code checker
    save       what is new, what is spent, and whether to go on
    write      the answer, by the same writer, checked again as a whole
    ask        leave the answer with an approver, and stop working
    finish     what the approver said; an approved finding becomes a past case
    fail       the job could not go on

``rounds`` does the first five, ``answer`` the others. The order is not here: the state machine holds it
(``infra/modules/app/long_investigation.asl.json.tftpl``). Every step first asks ``_admitted``:
does the job still run, has it been cancelled, may the person still read the data, is it still the
same data? A "no" ends the job there. Every step can run twice: its result is kept once
(``ledger``), and what it writes besides is the same write again.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agentic_reporting.long_investigation import answer, rounds
from agentic_reporting.long_investigation.access import may_read, narrowest
from agentic_reporting.long_investigation.bench import Bench, NothingToExplain
from agentic_reporting.long_investigation.records import ENDED, Job
from agentic_reporting.long_investigation.step import Step, Stopped

RIGHTS_LOST = "You may no longer read the data this investigation uses, so it was stopped."
PAUSED = "The product was paused by its owner, so this was stopped."
STEPS: dict[str, Callable[[Step, int, dict[str, Any]], dict[str, Any]]] = {
    "start": rounds.start, "choose": rounds.choose, "test": rounds.test, "check": rounds.check,
    "save": rounds.save, "write": answer.write, "ask": answer.ask, "finish": answer.finish}


def run_step(bench: Bench, event: dict[str, Any]) -> dict[str, Any]:
    """Do one step. Returns ids and one word, ``go``, for the state machine's choices."""
    name, number = event["step"], int(event.get("round", 0))
    where = {"job": event["job"], "owner": event["owner"], "round": number}
    job = bench.records.job(event["owner"], event["job"])
    if job is None:                                 # deleted: nothing to work on, nobody to tell
        return {**where, "go": "stop"}
    if name == "fail":
        return {**where, "go": answer.fail(bench, job, event)}
    try:
        step = _admitted(bench, job)
        out = {"go": "stop"} if step is None else STEPS[name](step, number, event)
    except (Stopped, NothingToExplain) as stop:
        bench.records.end(job, "stopped", str(stop))
        out = {"go": "stop"}
    if out["go"] == "stop" and name == "ask":       # the job ended just before it could wait
        bench.states.answer(event["token"], job)
    return {**where, **out}


def _admitted(bench: Bench, job: Job) -> Step | None:
    """The questions every step asks first. None: the job is over."""
    if bench.records.progress(job)["status"] in ENDED:
        return None
    said = bench.records.said(job)
    if said is not None and said["what"] == "cancel":
        bench.records.end(job, "cancelled", "You stopped it.")
        return None
    if bench.paused:
        raise Stopped(PAUSED)
    groups = bench.directory.groups(job.person)
    readers = narrowest(job.readers, bench.data_readers())
    written = bench.ledger.read(job, "write")
    if written is not None:
        readers = narrowest(readers, written.out["readers"])
    if groups is None or not may_read(readers, groups):
        raise Stopped(RIGHTS_LOST)
    step = Step(bench, job, groups)
    step.same_data()
    return step
