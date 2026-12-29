"""Step 5, in GitHub Actions: change one prompt file or one spec file so that the new test passes.

    fix = write_fix(diagnosis, test, bench, model)       # written to the files; None: nothing was changed

The model gives edits (find this, put that), never a whole file, so a small fault stays a small change.
The path rule is ``files.check_path``. A fix that does not pass the new test is taken back and the
model gets a second try. It hears about the new test only, never about the hidden set.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, Field

from agentic_reporting.agents.improvement.ask import Question, ask, problem_of
from agentic_reporting.agents.improvement.files import content_problems
from agentic_reporting.agents.improvement.records import Diagnosis, Edit, FailingTest, Fix
from agentic_reporting.agents.improvement.write_test import Bench, summary
from agentic_reporting.core import prompts

REPAIR = prompts.load("improvement", "write_fix")
TRIES = 3


class FixReply(BaseModel):
    """The model's reply: edits of the diagnosed file, and why. It cannot name another file."""

    edits: list[Edit] = Field(min_length=1, max_length=3)
    why: str = Field(description="one sentence: what the change does; no quotation marks")


def write_fix(diagnosis: Diagnosis, test: FailingTest, bench: Bench, model: Any) -> Fix | None:
    """The first change with which the new test passes. When there is none, the file is as before."""
    desk, file = bench.runner.desk, str(diagnosis.file)
    old = desk.read(file)
    made: dict[str, Fix] = {}

    def problems(reply: FixReply) -> list[str]:
        found = problem_of(lambda: _record(diagnosis, reply))
        found = found or problem_of(lambda: apply_edits(old, reply.edits))
        if found:
            return found
        new = apply_edits(old, reply.edits)
        if found := content_problems(file, old, new):
            return found
        desk.write(file, new)
        outcome = bench.runner.run([test.case])[0]
        if outcome.passed:
            made["fix"] = _record(diagnosis, reply)
            return []
        desk.write(file, old)
        return ["with this change the new test still fails", *outcome.failures]

    ask(model, Question(REPAIR, _facts(diagnosis, test, old), FixReply, max_tokens=1500), problems, TRIES)
    return made.get("fix")


def apply_edits(text: str, edits: Sequence[Edit]) -> str:
    """``text`` with every edit made; ``ValueError`` when a passage is not there exactly once."""
    for edit in edits:
        times = text.count(edit.find)
        if times != 1:
            raise ValueError(f"find must stand in the file exactly once; this stands there {times} times: "
                             f"{edit.find[:80]}")
        text = text.replace(edit.find, edit.replace)
    return text


def _record(diagnosis: Diagnosis, reply: FixReply) -> Fix:
    return Fix(diagnosis_id=diagnosis.id, file=str(diagnosis.file), edits=tuple(reply.edits), why=reply.why)


def _facts(diagnosis: Diagnosis, test: FailingTest, file_text: str) -> str:
    case = test.case.model_dump_json(include={"input", "checks"}, indent=1)
    failed = "\n".join(test.fails_today)
    return (f"DIAGNOSIS\n{summary(diagnosis)}\n\nTEST THAT FAILS TODAY\n{case}\n\nWHY IT FAILS\n{failed}\n\n"
            f"FILE {diagnosis.file}\n{file_text}")
