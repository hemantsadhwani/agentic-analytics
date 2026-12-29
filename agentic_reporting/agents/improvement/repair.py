"""Steps 4 to 7 for one diagnosis: test, fix, gate, note. Runs in GitHub Actions and in the proof.

    note = repair(diagnosis, Workshop(root, db, models))

When the outcome is "proposed", the fix and the new test are in the files under ``root``. When it is
"dropped", the files are as they were.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from agentic_reporting.agents.improvement.ask import DEEPSEEK, Models
from agentic_reporting.agents.improvement.cases import KNOWN, as_yaml
from agentic_reporting.agents.improvement.fix import write_fix
from agentic_reporting.agents.improvement.gate import Gate
from agentic_reporting.agents.improvement.records import Diagnosis, FailingTest, Note
from agentic_reporting.agents.improvement.run_cases import Runner
from agentic_reporting.agents.improvement.write_test import Bench, write_test


@dataclass(frozen=True)
class Workshop:
    """One copy of the repo, the sales database, and the models."""

    root: Path
    db: Path
    models: Models


def repair(diagnosis: Diagnosis, shop: Workshop) -> Note:
    """Try to repair one diagnosed fault, and say what became of it."""
    bench = Bench(Runner(shop.root, shop.db, shop.models))
    if reason := _cannot_start(diagnosis, bench):
        return Note(diagnosis=diagnosis, outcome="dropped", why=reason)
    test = write_test(diagnosis, bench, shop.models[DEEPSEEK])
    if test is None:
        return Note(diagnosis=diagnosis, outcome="dropped", why="no test could show the fault")
    return _fix_and_judge(diagnosis, test, bench, shop)


def _cannot_start(diagnosis: Diagnosis, bench: Bench) -> str | None:
    """Why there is nothing to do here: no file, a file of somebody else, or a file that changed since."""
    if diagnosis.file is None:
        return "no prompt and no spec explains it: a person must look at the code"
    desk = bench.runner.desk
    if diagnosis.file not in desk.of_agent(diagnosis.group.agent):
        return f"{diagnosis.file} is no file that the team may change for {diagnosis.group.agent}"
    if desk.hash(diagnosis.file) != diagnosis.file_hash:
        return "the file changed after the diagnosis"
    return None


def _fix_and_judge(diagnosis: Diagnosis, test: FailingTest, bench: Bench, shop: Workshop) -> Note:
    file, desk = str(diagnosis.file), bench.runner.desk
    old, gate = desk.read(file), Gate(bench.runner, file)
    before = gate.measure()
    fix = write_fix(diagnosis, test, bench, shop.models[DEEPSEEK])
    if fix is None:
        return Note(diagnosis=diagnosis, outcome="dropped", why="no change made the new test pass", test=test)
    new_test_passes = bench.runner.run([test.case])[0].passed
    result = gate.judge(before, gate.measure_again(before), new_test_passes)
    outcome, why = "proposed", "it passed the gate"
    if result.passed:
        _keep(test, shop.root)
    else:
        desk.write(file, old)
        outcome, why = "dropped", "; ".join(result.refused_for)
    return Note(diagnosis=diagnosis, outcome=outcome, why=why, test=test, fix=fix, gate=result)


def _keep(test: FailingTest, root: Path) -> None:
    """Add the new test to the agent's known cases, in a file of its own."""
    path = root / KNOWN / test.case.agent / f"{test.case.id}.yaml"
    path.write_text(as_yaml(test.case), encoding="utf-8", newline="\n")
