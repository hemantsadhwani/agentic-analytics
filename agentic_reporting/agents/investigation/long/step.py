"""One step at work: the job, who asks as they are now, and what a step may keep.

``steps.run_step`` makes a ``Step`` after it asked the questions every step asks first. The work
itself is in ``rounds`` and ``answer``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from agentic_reporting.agents.investigation.long.access import narrowest
from agentic_reporting.agents.investigation.long.bench import Allowance, Bench, Round, restore
from agentic_reporting.agents.investigation.long.cases import Case
from agentic_reporting.agents.investigation.long.ledger import Done
from agentic_reporting.agents.investigation.long.records import Job
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.data.doc_search import EVERYONE

WRITER_CALLS = 3                 # the summary, its repair, and one to spare


class Stopped(Exception):  # noqa: N818  (what happened, not an error)
    """The job must end now, for a reason a person can read. Not a failure."""


class CheckFailed(Exception):
    """The written answer did not pass its checks: nobody gets to see it."""


@dataclass(frozen=True)
class Step:
    """One step at work: the job, and the person's groups as they are now. ``bench`` reads the data the
    job began with."""
    bench: Bench
    job: Job
    groups: frozenset[str]

    def kept(self, name: str) -> dict[str, Any]:
        done = self.bench.ledger.read(self.job, name)
        if done is None:
            raise RuntimeError(f"step {name} was never finished")
        return done.out

    def run(self, rounds: list[Round], allowance: Allowance) -> Run:
        return restore(self.bench, self.job, self.groups, rounds, allowance)

    def once(self, name: str, work: Callable[[], Done]) -> dict[str, Any]:
        """The step's kept result; ``work`` makes it when there is none."""
        return self.bench.ledger.once(self.job, name, work).out


def before_round(step: Step, number: int) -> dict[str, Any]:
    """What round ``number - 1`` saved, or the beginning."""
    if number == 1:
        return {"news": [], "stale": 0, "spent": 0.0, "calls": 0}
    return step.kept(f"save.{number - 1}")


def readers_so_far(step: Step, *more: list[str]) -> list[str]:
    """Who may read everything this job has found, with ``more`` added to it."""
    return narrowest(step.bench.records.progress(step.job).get("readers", [EVERYONE]), *more)


def past_cases(step: Step) -> list[Case]:
    """The similar cases found at the start that are still there and that this person may STILL read."""
    if step.bench.cases is None:
        return []
    found = [step.bench.cases.read(case_id, step.groups) for case_id in step.kept("start")["similar"]]
    return [case for case in found if case is not None]
