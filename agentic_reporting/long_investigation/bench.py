"""What a step works with, and how it gets the investigation back.

No worker remembers anything between two steps. ``restore`` builds the same ``Run`` the quick
investigation uses: scope and periods from the job's record, the totals measured again on the same
version of the data, and every checked result of the rounds before from the ledger. So a step gives
the same answer on a fresh worker as on a warm one.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

from agentic_reporting.investigate.agents import cut_key
from agentic_reporting.investigate.investigator import Investigator, prepare
from agentic_reporting.investigate.limits import caps
from agentic_reporting.investigate.plan import Within
from agentic_reporting.investigate.playbook import load as load_playbook
from agentic_reporting.investigate.run import Run
from agentic_reporting.investigate.tasks import Found, Result, Task
from agentic_reporting.long_investigation import codec
from agentic_reporting.long_investigation.access import Directory
from agentic_reporting.long_investigation.cases import Cases
from agentic_reporting.long_investigation.data import version_of
from agentic_reporting.long_investigation.ledger import Ledger
from agentic_reporting.long_investigation.records import Job, Records
from agentic_reporting.long_investigation.rules import LongRules, data_readers


class NothingToExplain(Exception):
    """The totals of the two periods cannot be compared: there is no investigation to run."""


@dataclass
class Bench:
    """Everything a step needs, built once per worker (``handler.bench_from_env``)."""
    records: Records
    ledger: Ledger
    investigator: Investigator | None      # the database, the models, the documents, the forecasts;
                                           # None: only what comes after the answer can be done (``here``)
    directory: Directory
    states: Any                            # ``states.StepFunctions``
    rules: LongRules
    cases: Cases | None = None
    data_readers: Callable[[], list[str]] = data_readers      # the groups that may read the sales data now
    paused: bool = False                   # the owner's kill switch (DEMO_ENABLED)
    clock: Callable[[], float] = field(default=time.time)

    def version(self) -> dict[str, str]:
        assert self.investigator is not None, "a step that reads data needs an investigator"
        return version_of(self.investigator.db, self.investigator.forecasts, self.investigator.docs)

    def day_is_open(self) -> bool:
        """False once everybody's dollars of today are used up: then no model is asked."""
        return self.ledger.budget is None or self.ledger.budget.under_cap()


@dataclass
class Round:
    """One finished round: its number, its tasks (skipped ones too) and their checked results."""
    number: int
    tasks: list[Task]
    results: list[Result]
    minimum: dict[str, Any] = field(default_factory=dict)      # round 1's scan (``code_first``)
    source: str = "standard"                                   # who chose: code, or the planner model


def rounds_before(bench: Bench, job: Job, number: int) -> list[Round]:
    """The rounds 1 to ``number - 1``, from the ledger."""
    return [_round(bench, job, n, f"check.{n}") for n in range(1, number)]


def _round(bench: Bench, job: Job, number: int, results_step: str | None) -> Round:
    chosen = bench.ledger.read(job, f"choose.{number}")
    if chosen is None:
        raise RuntimeError(f"round {number} was never chosen")
    checked = bench.ledger.read(job, results_step) if results_step else None
    return Round(number, [codec.task_from(task) for task in chosen.out["tasks"]],
                 [codec.result_from(result) for result in checked.out["results"]] if checked else [],
                 chosen.out["minimum"], chosen.out["source"])


def this_round(bench: Bench, job: Job, number: int) -> Round:
    """The round being worked on: its tasks, no results yet."""
    return _round(bench, job, number, None)


@dataclass(frozen=True)
class Allowance:
    """What one step may spend on models."""
    usd: float
    calls: int


def _for_groups(investigator: Investigator, groups: frozenset[str]) -> Investigator:
    """The investigator with only the documents these groups may read."""
    docs = investigator.docs
    if docs is None:
        return investigator
    return replace(investigator, docs=replace(docs, chunks=docs.readable(groups)))


def restore(bench: Bench, job: Job, groups: frozenset[str], rounds: list[Round],
            allowance: Allowance) -> Run:
    """The investigation as it stood after ``rounds``, ready for the next step. ``groups``: the
    person's groups as asked a moment ago."""
    assert bench.investigator is not None, "a step that reads data needs an investigator"
    allowed = allowance if bench.day_is_open() else Allowance(0.0, 0)
    base = _for_groups(bench.investigator, groups)
    step_caps = bench.rules.caps(caps(load_playbook(base.playbook_path)), allowed.usd, allowed.calls)
    run, _, why = prepare(replace(base, owner=job.owner, run_caps=step_caps, planner_mode="when_needed"),
                          job.gate, job.question)
    if run is None:
        raise NothingToExplain(why)
    run.id = run.board.id = job.id
    asked_planner = any(one.source in ("model", "repaired") for one in rounds)
    run.board.plan_source = "planner" if asked_planner else "standard"
    for one in rounds:
        _put_back(run, one)
    return run


def _put_back(run: Run, one: Round) -> None:
    """The tasks of one round, what each found, and what may not be measured again."""
    run.board.add(one.tasks)
    run.next_id = max([run.next_id, *(int(task.id[1:]) for task in one.tasks)])
    if one.minimum:
        run.minimum_task, run.minimum_cuts = one.minimum["task"], list(one.minimum["cuts"])
        run.kept_cuts = list(one.minimum["kept"])
    tasks = {task.id: task for task in one.tasks}
    for result in one.results:
        task = tasks[result.task_id]
        run.board.finish(task, result.status, result.ms, result.note, result.found)
        task.steps = list(result.steps)
        for key in measured_by(task, result):
            run.claim(key, task.id)
        if result.status == "failed":
            run.board.unfinished_add(f"{task.label} ({task.id}): {result.note}")


def measured_by(task: Task, result: Result) -> list[Any]:
    """What this task really measured, by the keys of ``Run.claim``. A task that failed measured
    nothing, so its splits may be chosen again."""
    if result.status != "done":
        return []
    keys: list[Any] = [cut_key(cut["dimension"], Within(**cut["within"]) if cut["within"] else None)
                       for cut in result.record.get("cuts", [])]
    if task.agent == "relationships":
        keys.append(("relationships", result.record["question"]))
    if task.agent == "documents":
        keys.append(("documents", tuple(task.terms)))
    return keys


def found_in(rounds: list[Round]) -> list[Found]:
    return [found for one in rounds for result in one.results for found in result.found]
