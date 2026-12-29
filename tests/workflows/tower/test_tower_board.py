"""The live board: rows written as the work happens, and what the page gets of them."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from agentic_reporting.core import progress
from agentic_reporting.core.store.memory import MemoryStore
from agentic_reporting.workflows.tower.board import (
    Result,
    Worklog,
    agents_at_work,
    board_of,
    cost_of,
    rows_of,
    specialists_of,
)
from agentic_reporting.workflows.tower.records import Case, Decision, Replay, open_case
from agentic_reporting.workflows.tower.sighting import RangeMiss

NOW = datetime(2026, 12, 29, 9, 30, tzinfo=UTC)


class Clock:
    """A clock that a test moves by hand."""

    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def case() -> Case:
    return open_case(RangeMiss(series="Bikes", month="2013-06", forecast=100, actual=60),
                     trace_id="0123456789abcdef", release="local", opened_at=NOW,
                     replay=Replay(run="r-1", owner="u:asha"))


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def log(case: Case, clock: Clock) -> Worklog:
    return Worklog(MemoryStore(), case, clock)


def shown(log: Worklog, case: Case) -> dict[str, tuple[str, str]]:
    """What the board says of each step and specialist: its state and its line."""
    board = board_of(case, rows_of(log.state, case))
    return {row.specialist or row.step: (row.state, row.found) for row in board.rows}


def test_a_new_case_shows_every_step_waiting(log: Worklog, case: Case) -> None:
    rows = shown(log, case)
    assert list(rows) == ["open", "investigate", "sales", "forecast", "documents", "relationships", "review",
                          "propose", "rules", "wait_for_person", "act", "close"]
    assert {state for state, _ in rows.values()} == {"waiting"}


def test_a_step_says_when_it_started_how_long_it_took_and_what_it_cost(log: Worklog, case: Case,
                                                                       clock: Clock) -> None:
    log.begin("open")
    clock.now += timedelta(seconds=2.5)
    log.end("open", Result("The case may run.", cost_usd=0.002))
    row = board_of(case, rows_of(log.state, case)).rows[0]
    assert (row.state, row.started_at, row.seconds, row.found) == ("done", NOW, 2.5, "The case may run.")
    assert cost_of(log.rows) == 0.002


def test_each_specialist_has_its_own_row_while_the_team_works(log: Worklog, case: Case) -> None:
    listen = specialists_of(log)
    task = {"agent": "sales", "status": "running"}
    log.begin("investigate")
    listen("investigation", {"tasks": [task, {"agent": "documents", "status": "queued"}], "findings": []})
    assert agents_at_work(log.rows) == 1
    assert shown(log, case)["documents"] == ("waiting", "")
    listen("investigation", {"tasks": [{**task, "status": "done"}],
                             "findings": [{"agent": "sales", "lines": ["Reseller fell by 445.", "More."]}]})
    assert shown(log, case)["sales"] == ("done", "Reseller fell by 445.")


def told(states: list[str], *lines: list[str]) -> dict[str, Any]:
    """The investigation's state: tasks of the relationship specialist, and a finding for each of ``lines``."""
    return {"tasks": [{"agent": "relationships", "status": state} for state in states],
            "findings": [{"agent": "relationships", "lines": found} for found in lines]}


NOTHING = ("done", "Found nothing about this part.")
BROKEN = ("failed", "Found nothing: it could not finish.")


@pytest.mark.parametrize(("wire", "expected"), [
    (told(["done"]), NOTHING),
    (told(["done"], []), NOTHING),
    (told(["done"], [], ["Bikes holds three groups."]), ("done", "Bikes holds three groups.")),
    (told(["done", "failed"]), NOTHING),
    (told(["done", "failed"], ["Bikes holds three groups."]), ("done", "Bikes holds three groups.")),
    (told(["failed"]), BROKEN),
    (told(["skipped"]), NOTHING),
    ({"tasks": told(["done"])["tasks"]}, NOTHING),
    ({"tasks": told(["done"])["tasks"], "findings": [{"agent": "relationships"}]}, NOTHING)])
def test_a_specialist_that_ends_never_stays_at_work(log: Worklog, case: Case, wire: dict[str, Any],
                                                    expected: tuple[str, str]) -> None:
    log.begin("investigate")
    with progress.updates(specialists_of(log)):         # as in a run: an error in the listener is hidden
        progress.update("investigation", told(["running"]))
        progress.update("investigation", wire)
    assert shown(log, case)["relationships"] == expected
    assert agents_at_work(log.rows) == 0


@pytest.mark.parametrize("wire", [{}, told(["queued"])])
def test_a_state_that_says_nothing_new_changes_no_row(log: Worklog, case: Case, wire: dict[str, Any]) -> None:
    log.begin("investigate")
    listen = specialists_of(log)
    listen("investigation", told(["running"]))
    listen("investigation", wire)
    assert shown(log, case)["relationships"] == ("running", "")


def test_a_specialist_whose_start_was_missed_still_shows_what_it_found(log: Worklog, case: Case) -> None:
    log.begin("investigate")
    specialists_of(log)("investigation", told(["done"], ["Bikes holds three groups."]))
    assert shown(log, case)["relationships"] == ("done", "Bikes holds three groups.")


def test_no_agent_is_at_work_after_the_investigation_ended(log: Worklog, case: Case) -> None:
    log.begin("investigate")
    log.begin("investigate", "sales")
    log.end("investigate", Result("Sales fell."))
    assert shown(log, case)["sales"] == ("failed", "The investigation ended before this one reported.")
    log.begin("investigate", "documents")               # a late word from a thread that was given up
    assert shown(log, case)["documents"] == ("done", "Was not asked this time.")
    assert agents_at_work(log.rows) == 0


def test_a_specialist_that_was_not_asked_says_so_once_the_team_is_done(log: Worklog, case: Case) -> None:
    log.begin("investigate")
    log.end("investigate", Result("Sales fell."))
    assert shown(log, case)["relationships"] == ("done", "Was not asked this time.")


def test_a_case_that_closed_early_has_no_row_for_the_steps_it_skipped(log: Worklog, case: Case) -> None:
    log.begin("open")
    log.end("open", Result("The case may run."))
    closed = case.changed(status="close", closed_as="dismissed")
    assert list(shown(log, closed)) == ["open", "close"]
    assert shown(log, closed)["close"] == ("done", "An approver said it is no real change.")


def test_a_persons_yes_ends_the_wait(log: Worklog, case: Case) -> None:
    log.begin("wait_for_person")
    yes = Decision(decision="approve", by="u:asha", at=NOW + timedelta(minutes=4))
    waiting = Case.model_validate({**case.model_dump(), "status": "wait_for_person"})
    assert shown(log, waiting)["wait_for_person"] == ("running", "")
    board = board_of(waiting.changed(decision=yes), log.rows)
    row = next(row for row in board.rows if row.step == "wait_for_person")
    assert (row.state, row.seconds, row.found) == ("done", 240.0, "An approver said yes.")


def test_a_dismissal_and_a_silence_end_the_wait_in_their_own_words(log: Worklog, case: Case) -> None:
    log.begin("wait_for_person")
    waiting = Case.model_validate({**case.model_dump(), "status": "wait_for_person"})
    ends = {ending: shown(log, waiting.changed(status="close", closed_as=ending))["wait_for_person"]
            for ending in ("dismissed", "not_decided")}
    assert ends == {"dismissed": ("done", "An approver said it is no real change."),
                    "not_decided": ("done", "Nobody decided on the ticket.")}


def test_what_still_ran_when_the_step_failed_is_marked(log: Worklog, case: Case) -> None:
    log.begin("investigate")
    log.begin("investigate", "sales")
    log.fail_running()
    assert shown(log, case)["sales"] == shown(log, case)["investigate"] == ("failed", "This step failed.")


def test_another_worker_goes_on_with_the_same_rows(log: Worklog, case: Case, clock: Clock) -> None:
    log.begin("open")
    log.end("open", Result("The case may run."))
    again = Worklog(log.state, case, clock)
    again.begin("investigate")
    assert set(rows_of(log.state, case)) == {"open", "investigate"}
