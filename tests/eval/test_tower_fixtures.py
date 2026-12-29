"""The page fixtures are what the records make today, and their figures are the forecast store's."""

from __future__ import annotations

import json
from pathlib import Path

from agentic_reporting.workflows.tower.records import PATHS
from eval import tower_fixtures

STORE_ROWS = Path(tower_fixtures.__file__).parent / "datasets" / "golden" / "demand_review_cases.json"


def test_the_committed_fixtures_are_current() -> None:
    built = {f"{name}.json": tower_fixtures.as_text(page) for name, page in tower_fixtures.build().items()}
    committed = {path.name: path.read_text(encoding="utf-8") for path in tower_fixtures.FOLDER.glob("*.json")}
    assert committed == built, "run: python -m eval.tower_fixtures"


def test_there_is_a_case_and_a_board_at_every_step() -> None:
    reached = {step: case.status for step, case in tower_fixtures.cases_by_step().items()}
    assert reached == {step: step for step in PATHS["outside_range"]}


def test_every_miss_is_a_row_of_the_store_outside_its_range() -> None:
    rows = {(row["series_id"], row["period"]): row["store_row"]
            for row in json.loads(STORE_ROWS.read_text(encoding="utf-8"))["cases"] if row["kind"] == "data"}
    cases = [*tower_fixtures.cases_by_step().values(), *tower_fixtures.other_cases().values()]
    for case in cases:
        if case.kind == "outside_range":
            row, facts = rows[case.series, case.month], {fact.name: fact.value for fact in case.facts}
            assert (facts["forecast_units"], facts["actual_units"]) == (row["p50"], row["actual"])
            assert not row["p10"] <= row["actual"] <= row["p90"]
