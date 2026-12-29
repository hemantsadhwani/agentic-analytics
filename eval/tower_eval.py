"""The control tower, whole: does each month open the right cases, and does each reach the right end?

    python -m eval.tower_eval --fake            # offline, $0

It presses the replay button for every month of ``datasets/golden/tower_cases.json`` in ``TowerWorld``: the
watcher, the store, the state machine's own definition, the investigation's code and the demand agent are
real; the models are scripted and the action agent is a stand-in. So it proves the workflow, not a model.
A real run needs a deployed tower, and has not been made: real seconds are not measured.

Every month runs twice. The second time each step's worker is killed once after its work was done and
before AWS heard of it. The cases, their ends and the dollars must be the same.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentic_reporting.core.refusals import NotNow
from agentic_reporting.workflows.tower.records import ORG, Case
from eval.demand_sample import sample
from eval.state_machine import Died
from eval.tower_world import TowerWorld

HERE = Path(__file__).resolve().parent
DB = HERE.parent / "samples" / "adventureworks.sqlite"
GOLDEN = HERE / "datasets" / "golden" / "tower_cases.json"
OWNER = "u:tower-eval"
LIVE_LOOK = {"go": "watch", "month": "", "run": "", "owner": ORG}      # what the EventBridge rule sends


@dataclass(frozen=True)
class Outcome:
    """What one look at a month left behind."""
    ends: dict[str, list[str]]              # series -> the verdict, the ticket or how it closed, for whom
    calls: int                              # what the scripted models were asked
    usd: float


def end_of(case: Case) -> list[str]:
    """How a case ended its first run, in the words of the golden file."""
    verdict = case.review.verdict if case.review else ""
    if case.status == "wait_for_person":
        return [verdict, case.action.kind, case.action.owner]
    return [verdict, case.closed_as or f"stopped at {case.status}", ""]


def look(world: TowerWorld, month: str, live: bool) -> Outcome:
    """One look at ``month``: a replay, or the live look at the newest month."""
    owner = ORG if live else OWNER
    if live:
        world.machine.start_execution(stateMachineArn="tower", name="live", input=json.dumps(LIVE_LOOK))
        world.finish()
    else:
        world.press(OWNER, month)
    return Outcome({case.series: end_of(case) for case in world.cases(owner)}, len(world.model.asked),
                   round(world.budget.status()["spent_usd"], 6))


def kill_each_step_once(world: TowerWorld) -> set[tuple[str, str]]:
    """From now on the worker of every step dies once, after its work. Returns the set of who died."""
    killed: set[tuple[str, str]] = set()

    def die(payload: dict[str, Any]) -> None:
        step = (payload["step"], payload.get("case", ""))
        if step not in killed:
            killed.add(step)
            raise Died
    world.after_step = die
    return killed


def check_month(month: str, golden: dict[str, Any], fresh: Any) -> list[str]:
    """Every way in which ``month`` differs from the golden file; prints one line of numbers."""
    if not golden["opens"]:
        return _refused(month, fresh())
    live = bool(golden["gaps"])
    outcome = look(fresh(), month, live)
    world = fresh()
    killed = kill_each_step_once(world)
    again = look(world, month, live)
    a_case = outcome.calls / max(len(outcome.ends), 1)
    print(f"{month}  opened {len(outcome.ends)}  model calls {outcome.calls} ({a_case:.1f} a case)  "
          f"steps killed once {len(killed)}")
    wrong = []
    if list(outcome.ends.items()) != list(golden["ends"].items()):
        wrong.append(f"{month}: expected {golden['ends']}, got {outcome.ends}")
    if not killed or again != outcome:
        wrong.append(f"{month}: with killed workers {again}, without {outcome}")
    return wrong


def _refused(month: str, world: TowerWorld) -> list[str]:
    try:
        world.press(OWNER, month)
    except NotNow as refusal:
        print(f"{month}  no case: {refusal}")
        return [] if not world.machine.executions else [f"{month}: refused, but a run was started"]
    return [f"{month}: has nothing to find, and was replayed"]


def main(argv: list[str] | None = None) -> int:
    """Check every golden month; 0 when all are right."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--fake", action="store_true", required=True, help="scripted models, offline, $0")
    parser.parse_args(argv)
    if not DB.is_file():
        print(f"TOWER EVAL FAIL: {DB} is missing; python samples/load_adventureworks.py")
        return 1
    made = sample(DB)
    months = json.loads(GOLDEN.read_text(encoding="utf-8"))["months"]
    wrong = [line for month, golden in months.items()
             for line in check_month(month, golden, lambda: TowerWorld(made, DB))]
    print("real seconds and real dollars a case: not measured (the models here are scripted)")
    print("the ticket's draft is not in the counts: one more call for each case that waits, at most two")
    print("\n".join(["TOWER EVAL FAIL", *wrong]) if wrong else "TOWER EVAL PASS")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
