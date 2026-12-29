"""New data, an outage and the last steps of a long investigation (ADR-0049): what still counts when
something around the job changes or does not answer. Offline, through the deployed definition."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from investigate_helpers import AW
from long_helpers import FALL, World, remember_queries

from agentic_reporting.agents.investigation.long import data, steps
from agentic_reporting.agents.investigation.long.forget import MARK, everything
from agentic_reporting.agents.investigation.long.records import AT_THE_END, SAVED, rank
from agentic_reporting.agents.sales_chat.session import forget_everything

pytestmark = [pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite"),
              pytest.mark.filterwarnings("ignore::UserWarning")]


@pytest.fixture(autouse=True, scope="module")
def _quick() -> Any:
    with pytest.MonkeyPatch.context() as patch:
        remember_queries(patch)
        yield


def before(world: World, name: str, do: Any) -> None:
    """``do`` happens just before the first step called ``name``."""
    plain, done = world.machine.invoke, []

    def invoke(payload: dict[str, Any]) -> dict[str, Any]:
        if payload["step"] == name and not done:
            done.append(1)
            do()
        return plain(payload)

    world.machine.invoke = invoke


# --- new data goes live while a job runs ------------------------------------------------------------------

@pytest.fixture(scope="module")
def doubled(tmp_path_factory: Any) -> Path:
    """The next version of the sales: the same file, every reseller sale twice as big."""
    path = tmp_path_factory.mktemp("next") / AW.name
    shutil.copy2(AW, path)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE FactResellerSales SET SalesAmount = SalesAmount * 2")
    db.close()
    return path


@pytest.mark.parametrize("name", ["choose", "test", "check", "save", "write"])
def test_new_data_in_the_middle_changes_nothing_in_the_answer(name: str, doubled: Path) -> None:
    quiet, busy = World(), World()
    expected = quiet.answer(quiet.finished())["text"]
    job = busy.start()
    before(busy, name, lambda: busy.new_data(doubled))
    busy.run(job)
    assert busy.progress(job)["status"] == "done" and busy.answer(job)["text"] == expected
    later = busy.answer(busy.finished())["text"]                    # asked after it: the new numbers
    assert "Total sales fell from" in later and later != expected


def test_a_day_long_job_reads_its_own_data_on_a_worker_that_never_saw_it(
        doubled: Path, tmp_path: Path, monkeypatch: Any) -> None:
    """Hours later: other machines, new data every few steps. The copy comes from the files of the job."""
    quiet = World()
    expected = quiet.answer(quiet.finished())["text"]
    world, workers = World(), iter(range(1_000))
    plain = world.machine.invoke

    def invoke(payload: dict[str, Any]) -> dict[str, Any]:
        monkeypatch.setattr(data.tempfile, "gettempdir", lambda: str(tmp_path / f"worker-{next(workers)}"))
        world.now += 3600
        out = plain(payload)
        world.new_data(doubled)
        return out

    world.machine.invoke = invoke
    started = world.now
    job = world.start()
    world.run(job)
    assert world.now - started > 10 * 3600 and world.progress(job)["status"] == "done"
    assert world.answer(job)["text"] == expected


def test_a_release_that_changes_a_metric_stops_the_job(monkeypatch: Any, tmp_path: Path) -> None:
    other = tmp_path / "metrics.yaml"
    other.write_text("another meaning", encoding="utf-8")
    world = World()
    job = world.start()
    before(world, "check", lambda: monkeypatch.setattr(data, "DEFINITIONS", (other,)))
    world.run(job)
    progress = world.progress(job)
    assert progress["status"] == "stopped" and "the metric definitions" in progress["why"]


def test_the_answer_says_on_which_data_it_was_made() -> None:
    world = World()
    assert "Made on data complete to 29 November 2013." in world.answer(world.finished())["text"]


# --- "forget everything" -----------------------------------------------------------------------------------

def test_forget_everything_holds_for_a_job_that_is_not_done() -> None:
    world = World()
    job = world.start()
    forget_everything(world.raw_store, "u:asha", "", world.cases)
    world.now += 60
    world.run(job)
    assert world.progress(job)["status"] == "done"                      # the answer stands
    assert world.cases.mine("u:asha") == [] and world.vectors._rows == {}
    assert world.raw_store.get("org", "past_case", job) is None
    later = world.finished("asha")                                      # asked after it: remembered again
    assert world.cases.mine("u:asha") == [later]


def test_forget_everything_at_the_moment_a_case_is_saved() -> None:
    world = World()
    real = world.cases.save

    def save(case: Any) -> None:
        real(case)
        everything(world.raw_store, "u:asha", world.now)                # rows only: no search at hand

    world.cases.save = save
    world.finished()
    assert world.cases.mine("u:asha") == [] and world.vectors._rows == {}


def test_forget_everything_works_while_the_feature_is_off() -> None:
    world = World()
    job, other = world.finished("asha"), world.finished("ben")
    text = forget_everything(world.raw_store, "u:asha", "", None)
    assert "1 past cases" in text and world.cases.mine("u:asha") == []
    assert world.raw_store.get("u:asha", MARK, "everything") is not None
    assert world.cases.read(job, {"sales"}) is None and world.cases.read(other, {"sales"}) is not None
    assert job in world.vectors._rows                                   # off: the search is not at hand
    assert [case.id for case in world.cases.similar(FALL, "total_sales", {"sales"})] == [other]
    assert set(world.vectors._rows) == {other}                          # the next search took it out


@pytest.mark.parametrize("on", [True, False])
def test_forget_everything_stores_nothing_for_who_never_used_the_feature(on: bool) -> None:
    world = World()
    world.start("ben")
    before_it = dict(world.raw_store._items)
    forget_everything(world.raw_store, "u:asha", "", world.cases if on else None)
    assert world.raw_store._items == before_it


def test_the_search_index_may_be_down_while_a_person_forgets() -> None:
    world = World()
    world.finished("asha")
    world.vectors.delete_vectors = lambda **_: 1 / 0
    forget_everything(world.raw_store, "u:asha", "", world.cases)
    assert world.cases.mine("u:asha") == [] and world.cases.similar(FALL, "total_sales", {"sales"}) == []


# --- an outage ----------------------------------------------------------------------------------------------

def test_a_service_that_is_down_for_minutes_costs_no_job() -> None:
    """The sign-in service does not answer eight times, once the step ``save`` has begun."""
    world = World()
    job = world.start()
    real, failed = world.directory.groups, []

    def groups(person: Any) -> Any:
        if world.invoked and world.invoked[-1]["step"] == "save" and len(failed) < 8:
            failed.append(1)
            raise ConnectionError("TooManyRequestsException")
        return real(person)

    world.directory.groups = groups
    ended = world.run(job)
    assert len(failed) == 8 and ended.pause_seconds == 5 + 10 + 20 + 40 + 4 * 60
    assert world.progress(job)["status"] == "done"


def test_an_answer_survives_a_search_index_that_is_down() -> None:
    world = World()
    job = world.start()
    world.vectors.put_vectors = lambda **_: 1 / 0
    ended = world.run(job)
    assert (ended.status, ended.error) == ("FAILED", "PastCaseNotKept")     # the alarm, not the job
    view = world.view("asha", job)
    assert view.status == "done" and view.answer is not None
    assert world.start()                                                    # and its person is free


def test_the_case_is_tried_again_on_its_own() -> None:
    world = World()
    job = world.start()
    real, failed = world.vectors.put_vectors, []

    def put(**named: Any) -> Any:
        if len(failed) < 3:
            failed.append(world.progress(job)["status"])
            raise ConnectionError("s3vectors")
        return real(**named)

    world.vectors.put_vectors = put
    assert world.run(job).status == "SUCCEEDED"
    assert failed == ["done"] * 3 and set(world.vectors._rows) == {job}


def test_a_deleted_case_does_not_come_back_with_a_second_write(monkeypatch: Any) -> None:
    """A slow attempt of ``write`` goes on after the next one ended the job, and after the person deleted
    the case."""
    world = World()
    job = world.start()
    real = steps.STEPS["write"]

    def slow_write(step: Any, number: int, event: dict[str, Any]) -> dict[str, Any]:
        monkeypatch.setitem(steps.STEPS, "write", real)
        for name in ("write", "keep"):
            world.step({**event, "step": name})
        assert world.cases.mine("u:asha") == [job]
        world.desk.delete_case(world.caller("asha"), job)
        return real(step, number, event)

    monkeypatch.setitem(steps.STEPS, "write", slow_write)
    assert world.run(job).status == "SUCCEEDED" and world.progress(job)["status"] == "done"
    assert world.cases.mine("u:asha") == [] and world.vectors._rows == {}


def test_a_stop_while_the_answer_is_written_is_a_stop() -> None:
    world = World()
    job = world.start()
    real = world.planner.complete

    def complete(**named: Any) -> Any:
        if world.invoked[-1]["step"] == "write":
            world.desk.cancel(world.caller("asha"), job)
        return real(**named)

    world.planner.complete = complete
    world.run(job)
    assert world.view("asha", job).status == "cancelled" and world.cases.mine("u:asha") == []


# --- money of an attempt that left no result --------------------------------------------------------------

def test_the_money_of_an_attempt_whose_result_could_not_be_kept_is_in_the_books(monkeypatch: Any) -> None:
    world = World()
    job = world.start()
    before(world, "write", lambda: monkeypatch.setattr(
        world.raw_store, "put", failing_put(world.raw_store.put, times=3)))
    world.run(job)
    assert world.progress(job)["status"] == "done"
    paid = 0.0004 * len(world.planner.asked)
    day = world.raw_store.get("u:asha", "budget", "2027-01-15")
    everybody = sum(counts["spent_usd"] for counts in world.budget.days.values())
    assert day["usd"] == pytest.approx(paid) and everybody == pytest.approx(paid)
    assert world.answer(job)["investigation"]["cost_usd"] == pytest.approx(paid - 3 * 0.0004)


def failing_put(real: Any, times: int) -> Any:
    failed: list[int] = []

    def put(owner: str, kind: str, *rest: Any) -> bool:
        if kind == "long_step" and len(failed) < times:
            failed.append(1)
            raise ConnectionError("the table did not answer")
        return real(owner, kind, *rest)
    return put


# --- forward only -------------------------------------------------------------------------------------------

def test_a_late_step_that_looked_long_ago_moves_nothing_back() -> None:
    """It read the progress before the job went on, and writes after it."""
    world = World()
    job = world.start()
    old: list[dict[str, Any]] = []
    before(world, "save", lambda: old.append(world.progress(job)))
    world.run(job)
    records, real = world.bench.records, world.bench.records.progress
    now = real(world.job(job))
    records.progress = lambda job_: old[-1]
    records.advance(world.job(job), rank(2, SAVED), doing="write", status="running")
    records.progress = real
    assert world.progress(job) == now and now["rank"] == AT_THE_END and now["status"] == "done"
