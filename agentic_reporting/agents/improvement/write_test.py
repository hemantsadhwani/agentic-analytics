"""Step 4, in GitHub Actions: write a test that fails today. A model writes it, code proves that it fails.

    test = write_test(diagnosis, bench, model)       # None: nobody could show the fault

The model does not invent the set-up of a test. It names a known case that uses the diagnosed file, and
code copies that case's files and settings. The model writes a new input and new checks.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field

from agentic_reporting.agents.improvement.ask import Question, ask, problem_of
from agentic_reporting.agents.improvement.cases import KNOWN, Case, Checks, read_cases, uses
from agentic_reporting.agents.improvement.records import Diagnosis, FailingTest
from agentic_reporting.agents.improvement.run_cases import Runner
from agentic_reporting.core import prompts

WRITE = prompts.load("improvement", "write_test")
TRIES = 3
SHOWN_CASES = 3


class NewTest(BaseModel):
    """The model's reply: a known case to start from, a new input, and what code checks."""

    like: str = Field(description="the id of one case from KNOWN CASES")
    input: str = Field(description="a new input of the same form")
    checks: Checks
    why: str = Field(description="one sentence: what this test shows; no quotation marks")


@dataclass(frozen=True)
class Bench:
    """What the writer and the fixer work with: the files, and a runner. No hidden set, by construction."""

    runner: Runner

    def known(self, agent: str) -> list[Case]:
        """The known cases of one agent."""
        return read_cases(self.runner.desk.root / KNOWN / agent)

    def known_about(self, diagnosis: Diagnosis) -> list[Case]:
        """The known cases of the diagnosed agent that use the diagnosed file."""
        return [case for case in self.known(diagnosis.group.agent) if uses(case, str(diagnosis.file))]


def write_test(diagnosis: Diagnosis, bench: Bench, model: Any) -> FailingTest | None:
    """A new case that fails on today's files, or None after three tries."""
    known = {case.id: case for case in bench.known_about(diagnosis)}
    if not known:
        return None
    made: dict[str, FailingTest] = {}

    def problems(reply: NewTest) -> list[str]:
        if reply.like not in known:
            return [f"like must be one of: {', '.join(known)}"]
        found = problem_of(lambda: _case(diagnosis, known[reply.like], reply))
        if found:
            return found
        case = _case(diagnosis, known[reply.like], reply)
        outcome = bench.runner.run([case])[0]
        if outcome.passed:
            return ["this test passes today, so it does not show the fault: change the input or the checks"]
        found = problem_of(lambda: _record(diagnosis, case, reply, outcome.failures))
        if not found:
            made["test"] = _record(diagnosis, case, reply, outcome.failures)
        return found

    text = _facts(diagnosis, bench, list(known.values())[:SHOWN_CASES])
    ask(model, Question(WRITE, text, NewTest, max_tokens=1500), problems, tries=TRIES)
    return made.get("test")


def _case(diagnosis: Diagnosis, like: Case, reply: NewTest) -> Case:
    fields = like.model_dump() | {"id": f"found-{diagnosis.id}", "input": reply.input, "checks": reply.checks,
                                  "sample": None}
    return Case.model_validate(fields)


def _record(diagnosis: Diagnosis, case: Case, reply: NewTest, fails: tuple[str, ...]) -> FailingTest:
    return FailingTest(diagnosis_id=diagnosis.id, case=case, why=reply.why, fails_today=fails)


def _facts(diagnosis: Diagnosis, bench: Bench, known: list[Case]) -> str:
    shown = [case.model_dump(mode="json", include={"id", "kind", "input", "checks"}) for case in known]
    return (f"DIAGNOSIS\n{summary(diagnosis)}\n\nFILE {diagnosis.file}\n"
            f"{bench.runner.desk.read(str(diagnosis.file))}\n\nKNOWN CASES\n{json.dumps(shown, indent=1)}")


def summary(diagnosis: Diagnosis) -> str:
    """The diagnosis as the models read it."""
    group = diagnosis.group
    return json.dumps({"agent": group.agent, "signal": group.signal, "reason": group.reason,
                       "times": group.count, "fault": diagnosis.fault, "file": diagnosis.file,
                       "description": diagnosis.description}, indent=1)
