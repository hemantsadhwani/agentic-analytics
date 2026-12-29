"""What one offline run of the tower really said, kept as the words of the page's examples.

    python -m eval.tower_run_record      # about a minute, $0: writes eval/datasets/tower_run.json

It presses the replay button for each month in ``TowerWorld`` and lets the watcher look at the newest month.
``eval/tower_fixtures.py`` builds its cases and boards from this file, so no sentence there is made up. A test
runs the tower again and compares, so the file is out of date as soon as a step says something else.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, TypeAdapter

from agentic_reporting.workflows.tower.board import rows_of
from agentic_reporting.workflows.tower.records import ORG, Case, Finding, Verdict
from agentic_reporting.workflows.tower.sighting import Fact
from eval.demand_sample import sample
from eval.tower_eval import DB, LIVE_LOOK, OWNER
from eval.tower_world import TowerWorld

RECORD = Path(__file__).resolve().parent / "datasets" / "tower_run.json"
MONTHS = ("2013-06", "2013-07", "2013-09")


class Said(BaseModel):
    """One case: what the agents left in it, and the line under each row of its board."""
    finding: Finding
    verdict: Verdict | None = None
    review_facts: list[Fact] = []
    ticket_title: str = ""
    ticket_body: str = ""
    found: dict[str, str]                   # by step ("review"), or by step and specialist


SaidByCase = TypeAdapter(dict[str, Said])


def name_of(case: Case) -> str:
    """The name of a case in the record: its month and its series."""
    return f"{case.month} {case.series}"


def said_in(world: TowerWorld, case: Case) -> Said:
    """What was said about ``case``."""
    rows = rows_of(world.state, case)
    return Said(finding=case.finding, verdict=case.review.verdict if case.review else None,
                review_facts=case.review.facts if case.review else [],
                ticket_title=case.action.title if case.action else "",
                ticket_body=case.action.body if case.action else "",
                found={name: row.found for name, row in rows.items() if row.found})


def run(world: TowerWorld) -> dict[str, Said]:
    """Every case of the three replay months, and the live one of the newest month."""
    for month in MONTHS:
        world.press(OWNER, month)
    world.machine.start_execution(stateMachineArn="tower", name="live", input=json.dumps(LIVE_LOOK))
    world.finish()
    return {name_of(case): said_in(world, case) for owner in (OWNER, ORG) for case in world.cases(owner)}


def kept() -> dict[str, Said]:
    """The committed record."""
    return SaidByCase.validate_json(RECORD.read_bytes())


def as_text(said: dict[str, Said]) -> str:
    """The record as its file holds it."""
    cases = SaidByCase.dump_python(said, mode="json", exclude_defaults=True)
    return json.dumps(dict(sorted(cases.items())), indent=1, ensure_ascii=False) + "\n"


def main() -> None:
    """Run the tower once and write the record."""
    said = run(TowerWorld(sample(DB), DB))
    RECORD.write_text(as_text(said), encoding="utf-8", newline="\n")
    print(f"wrote {RECORD.name}: {len(said)} cases")


if __name__ == "__main__":
    main()
