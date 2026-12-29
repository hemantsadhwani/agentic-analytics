"""The two runs of a case, on the state machine's own definition, with scripted models (``TowerWorld``)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("a2a")
pytest.importorskip("jwt")

from agentic_reporting.agents.action.tickets_contract import (  # noqa: E402
    OpenedTicket,
    OpenTicketIn,
    TicketsUnavailable,
)
from agentic_reporting.core.day_budget import MemoryBudget  # noqa: E402
from agentic_reporting.workflows.tower import store  # noqa: E402
from agentic_reporting.workflows.tower.board import board_of, rows_of  # noqa: E402
from agentic_reporting.workflows.tower.records import Case, Decision  # noqa: E402
from eval.demand_sample import sample  # noqa: E402
from eval.state_machine import Died  # noqa: E402
from eval.tower_world import TowerWorld  # noqa: E402

ASHA, VISITOR = "u:asha", "u:visitor-0123456789abcdef"


@pytest.fixture
def world(sales: Path) -> TowerWorld:
    return TowerWorld(sample(sales), sales)


def yes(world: TowerWorld, case: Case) -> None:
    """An approver says yes, as the decision route does it."""
    decided = case.changed(decision=Decision(decision="approve", by=ASHA, at=datetime.now(UTC)))
    assert store.save(world.state, decided)
    world.runs.act(case.id)


def waiting(world: TowerWorld, owner: str = ASHA) -> list[Case]:
    return [case for case in world.cases(owner) if case.status == "wait_for_person"]


class NoTickets:
    """A ticket system that does not answer."""

    def open(self, request: OpenTicketIn) -> OpenedTicket:
        raise TicketsUnavailable("The ticket system does not answer.")


def test_one_press_carries_each_case_to_a_person_or_to_its_end(world: TowerWorld) -> None:
    world.press(ASHA, "2013-09")
    bikes, components = world.cases(ASHA)
    assert {bikes.status, components.status} == {"wait_for_person"}
    assert (bikes.review.verdict, bikes.action.kind) == ("keep", "sales_change")
    assert (components.review.verdict, components.action.kind) == ("re_evaluate", "model_review")
    assert bikes.finding.clear_part is not None
    assert {run.status for run in world.machine.executions.values()} == {"SUCCEEDED"}


def test_the_case_goes_on_while_the_demand_planner_has_not_signed(world: TowerWorld) -> None:
    world.press(ASHA, "2013-09")
    case = world.cases(ASHA)[1]
    row = next(row for row in board_of(case, rows_of(world.state, case)).rows if row.step == "review")
    assert "A demand planner has not signed this yet" in row.found
    assert case.status == "wait_for_person"


def test_a_yes_opens_one_ticket_and_closes_the_case(world: TowerWorld) -> None:
    world.press(ASHA, "2013-09")
    case = waiting(world)[0]
    yes(world, case)
    world.finish()
    world.runs.act(case.id)                     # the yes is sent again
    world.finish()
    done = store.read(world.state, ASHA, case.id)
    assert (done.status, done.closed_as) == ("close", "ticket_opened")
    assert done.ticket.id == f"T-{case.id[2:]}"
    assert world.bench.tickets_today().tickets == 1


def test_a_case_that_was_dismissed_meanwhile_stops_at_the_next_step(world: TowerWorld) -> None:
    def dismiss(payload: dict[str, Any]) -> None:
        if payload["step"] == "review":
            case = store.read(world.state, ASHA, payload["case"])
            store.save(world.state, case.changed(status="close", closed_as="dismissed"))
    world.before_step = dismiss
    world.press(ASHA, "2013-09")
    assert {case.closed_as for case in world.cases(ASHA)} == {"dismissed"}
    assert world.tokens.asked == []


@pytest.mark.parametrize("when", ["before_step", "after_step"])
def test_a_worker_that_dies_at_every_step_loses_nothing_and_pays_once(world: TowerWorld, when: str) -> None:
    killed: set[tuple[str, str]] = set()

    def die_once(payload: dict[str, Any]) -> None:
        name = (payload["step"], payload.get("case", ""))
        if name not in killed:
            killed.add(name)
            raise Died
    setattr(world, when, die_once)
    world.press(ASHA, "2013-09")
    assert len(waiting(world)) == len(world.cases(ASHA)) == 2
    assert world.budget.status()["spent_usd"] == pytest.approx(0.004)        # two cases, two replies each
    assert len(killed) == 1 + 2 * 6                                          # the look, and six steps a case


def test_a_viewer_reads_names_and_months_never_our_codes(world: TowerWorld) -> None:
    world.press(ASHA, "2013-06")
    codes, said, forecast = ("|", "p50", "2013-06", "Total units"), {}, {}
    for case in world.cases(ASHA):
        rows = [row.found for row in board_of(case, rows_of(world.state, case)).rows]
        lines = said[case.series] = [*case.finding.sentences, *rows]
        forecast[case.series] = next(f.value for f in case.facts if f.name == "forecast_units")
        assert not [line for line in lines if any(code in line for code in codes)]
    canada, everything = said["Bikes|Canada"], said["total"]
    assert canada[0].startswith("Bikes in Canada: units sold fell from 699 in May 2013 to 269 in June 2013")
    assert (f"Forecast for Bikes in Canada in June 2013: {forecast['Bikes|Canada']:,.0f}; actual 269: "
            "outside the 80% band.") in canada
    assert everything[0].startswith("All products: units sold fell from 14,973")
    assert everything[2] == ("Forecast check: the actual 9,662 units in June 2013 was outside the 80% band "
                             f"the forecast expected (middle {forecast['total']:,.0f}).")


def test_a_step_that_keeps_failing_closes_the_case_and_says_where(world: TowerWorld) -> None:
    def break_rules(payload: dict[str, Any]) -> None:
        if payload["step"] == "rules":
            raise RuntimeError("no store")
    world.before_step = break_rules
    world.press(ASHA, "2013-09")
    assert {case.closed_as for case in world.cases(ASHA)} == {"failed"}
    failed = [run for name, run in world.machine.executions.items() if name.endswith("-first")]
    assert {run.status for run in failed} == {"FAILED"}                      # so the alarm rings


def test_a_yes_is_kept_when_the_ticket_cannot_be_opened(world: TowerWorld,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    world.press(ASHA, "2013-09")
    case, tickets = waiting(world)[0], world.bench.tickets
    world.bench.tickets = NoTickets()
    yes(world, case)
    world.finish()
    kept = store.read(world.state, ASHA, case.id)
    row = next(row for row in board_of(kept, rows_of(world.state, kept)).rows if row.step == "act")
    assert (kept.status, kept.said_yes, row.state) == ("act", True, "failed")
    assert "send it again" in row.found
    world.bench.tickets = tickets
    monkeypatch.setattr("agentic_reporting.workflows.tower.runs.AGAIN_SECONDS", 1)      # two minutes later
    world.runs.act(case.id)
    world.finish()
    assert store.read(world.state, ASHA, case.id).closed_as == "ticket_opened"


def test_an_act_run_without_a_yes_ends_and_leaves_the_case_waiting(world: TowerWorld) -> None:
    world.press(ASHA, "2013-09")
    case = waiting(world)[0]
    world.runs.act(case.id)
    world.finish()
    assert store.read(world.state, ASHA, case.id) == case
    run = next(run for name, run in world.machine.executions.items() if "-act-" in name)
    assert (run.status, run.pause_seconds) == ("SUCCEEDED", 0)


def test_a_mistake_in_our_own_code_is_not_tried_again(world: TowerWorld) -> None:
    asked: list[str] = []

    def refuse(payload: dict[str, Any]) -> None:
        if payload["step"] == "rules":
            asked.append(payload["case"])
            raise ValueError("no such move")
    world.before_step = refuse
    world.press(ASHA, "2013-09")
    assert len(asked) == len(set(asked)) == 2


def test_a_newer_replay_replaces_the_older_ones_of_the_same_owner_only(world: TowerWorld) -> None:
    first = world.press(ASHA, "2013-09").run_id
    other = world.press(VISITOR, "2013-09").run_id
    second = world.press(ASHA, "2013-09").run_id
    now = {(case.replay_run, case.closed_as) for case in world.cases(ASHA)}
    assert now == {(first, "not_decided"), (second, None)}
    assert {(case.replay_run, case.closed_as) for case in world.cases(VISITOR)} == {(other, None)}


def test_the_live_watcher_opens_the_data_gap_once(world: TowerWorld) -> None:
    for name in ("event-1", "event-2"):
        world.machine.start_execution(stateMachineArn="arn", name=name,
                                      input='{"go": "watch", "month": "", "run": "", "owner": "org"}')
        world.finish()
    (gap,) = world.cases("org")
    assert (gap.kind, gap.series, gap.month, gap.status) == ("data_gap", "Reseller", "2013-11",
                                                             "wait_for_person")
    assert (gap.action.owner, gap.review) == ("data-team", None)
    assert gap.finding.sentences[1].startswith("Reseller: units sold rose from")
    assert "Review" not in world.machine.executions[f"{gap.id}-first"].path


def test_a_case_does_not_run_when_the_days_budget_is_used_up(world: TowerWorld) -> None:
    world.bench.ledger.budget = MemoryBudget(10, 0.0)
    world.press(ASHA, "2013-09")
    case = world.cases(ASHA)[0]
    assert case.closed_as == "stopped_by_limit"
    first, *_, last = board_of(case, rows_of(world.state, case)).rows
    assert (first.step, first.state) == ("open", "done") and "budget" in first.found
    assert "limit" in last.found and "failed" not in last.found
    assert world.model.asked == []


def test_a_case_goes_on_without_the_demand_agent(world: TowerWorld) -> None:
    world.bench.reviews = None
    world.press(ASHA, "2013-09")
    assert {(case.status, case.review) for case in world.cases(ASHA)} == {("wait_for_person", None)}


def test_the_dollars_of_visitors_go_into_one_book(world: TowerWorld) -> None:
    world.press(VISITOR, "2013-09")
    world.press(ASHA, "2013-09")
    books = {owner: sum(item["usd"] for _, item in world.state.query(owner, "tower_replays"))
             for owner in ("org", ASHA, VISITOR)}
    assert books == {"org": pytest.approx(0.004), ASHA: pytest.approx(0.004), VISITOR: 0}
