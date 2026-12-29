"""The Operations rows of a case: one for each step in which an agent worked, and no second one."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("a2a")
pytest.importorskip("jwt")

from agentic_reporting.core import ops  # noqa: E402
from agentic_reporting.workflows.tower import steps  # noqa: E402
from agentic_reporting.workflows.tower.review import Answer  # noqa: E402
from eval.demand_sample import sample  # noqa: E402
from eval.state_machine import Died  # noqa: E402
from eval.tower_world import TowerWorld  # noqa: E402

ASHA = "u:asha"


@pytest.fixture
def world(sales: Path, monkeypatch: pytest.MonkeyPatch) -> TowerWorld:
    """The tower, with a demand agent whose note cost something. September opens two cases."""
    ask = steps.ask

    def paid(*given: Any) -> Answer:
        found = ask(*given)
        return Answer(found.said, found.review, cost_usd=0.0004)
    monkeypatch.setattr(steps, "ask", paid)
    monkeypatch.setenv("AR_RELEASE", "release-abc1234")
    return TowerWorld(sample(sales), sales)


def rows_of(world: TowerWorld) -> list[dict[str, Any]]:
    return ops.summary(world.state, cache=False)["recent"]


def test_each_step_with_an_agent_leaves_one_row(world: TowerWorld) -> None:
    world.press(ASHA, "2013-09")
    numbers = ops.numbers_by_agent(world.state)
    assert {agent: numbers[agent]["runs"] for agent in ("investigation", "demand_agent", "action")} == {
        "investigation": 2, "demand_agent": 2, "action": 2}
    assert numbers["action"]["cost_usd"] == 0.002 and numbers["demand_agent"]["cost_usd"] == 0.0008
    assert numbers["investigation"]["cost_usd"] > 0 and numbers["sales_chat"]["runs"] == 0
    assert {(row["status"], row["error"], row["release"]) for row in rows_of(world)} == {
        ("done", False, "release-abc1234")}


def test_without_a_ticket_to_write_the_action_agent_did_not_run(world: TowerWorld) -> None:
    world.press(ASHA, "2013-06")                   # five cases, one of them ends without a ticket
    numbers = ops.numbers_by_agent(world.state)
    assert (numbers["investigation"]["runs"], numbers["action"]["runs"]) == (5, 4)


def test_a_step_that_runs_again_is_not_counted_twice(world: TowerWorld) -> None:
    died: set[tuple[str, str]] = set()

    def die_once(payload: dict[str, Any]) -> None:
        step = (payload["step"], payload.get("case", ""))
        if step not in died:
            died.add(step)
            raise Died
    world.after_step = die_once
    world.press(ASHA, "2013-09")
    assert len(rows_of(world)) == 6


def test_a_step_that_breaks_is_an_error_of_its_agent(world: TowerWorld,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*given: Any) -> Any:
        raise ConnectionError("a private detail")
    monkeypatch.setattr(steps, "propose", broken)
    world.press(ASHA, "2013-09")
    numbers = ops.numbers_by_agent(world.state)["action"]
    assert numbers["runs"] == numbers["errors"] > 0
    assert "private" not in str(rows_of(world))


def test_a_row_names_no_person_and_no_case(world: TowerWorld) -> None:
    world.press(ASHA, "2013-09")
    text = str(rows_of(world))
    assert ASHA not in text and not [case.id for case in world.cases(ASHA) if case.id in text]
