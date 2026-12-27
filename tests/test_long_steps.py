"""The steps of a long investigation (ADR-0049): when it goes on, when it ends, and what it says.
Everything runs through the deployed definition (``long_helpers.World``). Offline."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from investigate_helpers import AW, RoleFake, follow
from long_helpers import NOW, SPREAD, WAIT, World, remember_queries, steady

from agentic_reporting.long_investigation import bench as benches
from agentic_reporting.long_investigation import codec, rules, step
from agentic_reporting.long_investigation.access import KEPT_SECONDS
from agentic_reporting.long_investigation.records import iso

PERCENT = "Why did gross margin percent change in Q1 2013?"
pytestmark = [pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite"),
              pytest.mark.filterwarnings("ignore::UserWarning")]


@pytest.fixture(autouse=True, scope="module")
def _quick() -> Any:
    with pytest.MonkeyPatch.context() as patch:
        remember_queries(patch)
        yield


def limits(**changes: Any) -> rules.LongRules:
    return rules.load().model_copy(update=changes)


def during(world: World, name: str, do: Any, *, after: bool = False) -> None:
    """Something happens in the world just before (or after) the first step called ``name``."""
    plain, done = world.machine.invoke, []

    def invoke(payload: dict[str, Any]) -> dict[str, Any]:
        first = payload["step"] == name and not done
        if first:
            done.append(1)
        if first and not after:
            do()
        out = plain(payload)
        if first and after:
            do()
        return out

    world.machine.invoke = invoke


def steps_done(world: World) -> list[str]:
    return [payload["step"] for payload in world.invoked]


# --- when the rounds end ---------------------------------------------------------------------------

def test_the_goal_ends_the_rounds_once_the_place_was_looked_into() -> None:
    world = World()
    job = world.start()
    world.run(job)
    progress = world.progress(job)
    assert (progress["status"], progress["rounds_ended"], progress["round"]) == ("waiting", "goal", 2)
    assert world.answer(job)["place"] == {"cut": "sales_territory_country", "part": "United Kingdom",
                                          "within_cut": None, "within_part": None}
    assert world.answer(job)["text"].endswith(
        "The clearest part of the change: United Kingdom, by sales territory country.")
    inside = [t for t in world.answer(job)["investigation"]["tasks"] if t["round"] == 2]
    assert "inside United Kingdom" in inside[0]["steps"][0]


def test_a_percent_ends_after_one_round_because_no_part_can_lead() -> None:
    """Its parts do not add up, so more rounds would pay for nothing."""
    world = World(planner=steady(FollowUp=[follow()] * 20))
    job = world.start(question=PERCENT)
    world.run(job)
    progress = world.progress(job)
    assert (progress["status"], progress["rounds_ended"], progress["round"]) == ("waiting", "no_parts", 1)
    assert "FollowUp" not in world.planner.asked
    assert world.answer(job)["text"].endswith("No part that was measured explains the change by itself.")


def test_three_rounds_with_nothing_new_end_it_and_leave_no_past_case() -> None:
    world = World(planner=steady(FollowUp=[follow()] * 20))
    job = world.finished(question=SPREAD)
    assert (world.progress(job)["rounds_ended"], world.progress(job)["round"]) == ("nothing_new", 3)
    assert world.answer(job)["place"] is None and world.cases.mine("u:asha") == []
    text = world.answer(job)["text"]
    assert "clearest part" not in text and text.endswith(
        "No part that was measured explains the change by itself.")


def test_a_number_that_did_not_change_is_not_said_to_have_no_parts() -> None:
    from agentic_reporting.long_investigation import judge

    def why(additive: bool, change: float) -> str:
        return judge.why_no_part_leads(SimpleNamespace(scope=SimpleNamespace(additive=additive),
                                                       total=SimpleNamespace(change=change)))
    assert [why(True, 0), why(False, 0.0), why(False, 2.5), why(True, 5)] == [
        "no_change", "no_parts", "no_parts", ""]


def test_a_part_that_is_small_or_moves_against_the_change_is_not_told_as_an_explanation() -> None:
    from agentic_reporting.long_investigation import judge
    world = World()
    job = world.start()
    world.run(job)
    made = world.bench.ledger.read(world.job(job), "check.2").out["results"]
    inside = next(f for r in made for f in map(codec._found_from, r["found"]) if f.cut and f.cut.within)
    run = type("Run", (), {"scope": world.job(job).scope, "total": inside.cut})()
    whole = abs(inside.cut.change)

    def told(change: float) -> bool:
        cut = inside.cut.model_copy(update={"change": change})
        return bool(judge.worth_telling(run, [replace(inside, cut=cut)]))
    assert inside.cut.change < 0
    assert told(-whole) and told(-0.1 * whole)
    assert not told(-0.09 * whole) and not told(0.5 * whole)


def test_no_split_is_measured_twice_in_all_the_rounds(monkeypatch: Any) -> None:
    monkeypatch.setattr("agentic_reporting.long_investigation.judge.goal_reached", lambda run, found: False)
    world = World(planner=steady(FollowUp=[follow()] * 20), limits=limits(stale_rounds=50, max_rounds=50))
    job = world.start(question=SPREAD)
    world.run(job)
    asked = [line for task in world.answer(job)["investigation"]["tasks"] for line in task["steps"]]
    assert len(asked) == len(set(asked)) > 15
    assert world.progress(job)["rounds_ended"] == "nothing_left"        # every split was measured


@pytest.mark.parametrize(("changes", "why"), [
    ({"max_rounds": 2, "stale_rounds": 10}, "rounds"), ({"usd": 0.006}, "budget"),
    ({"model_calls": 4}, "budget"), ({"running_hours": 0.5}, "time")])
def test_a_limit_ends_the_rounds_and_the_answer_is_still_written(changes: dict, why: str) -> None:
    world = World(planner=steady(cost=0.002, FollowUp=[follow()] * 20), limits=limits(**changes))
    during(world, "check", lambda: setattr(world, "now", NOW + 3600))
    job = world.start(question=SPREAD)
    world.run(job)
    progress = world.progress(job)
    assert (progress["status"], progress["rounds_ended"]) == ("waiting", why)
    assert world.answer(job)["check"]["ok"]


def test_the_shared_budget_of_the_day_ends_the_rounds_with_no_model_call() -> None:
    world = World(planner=steady(FollowUp=[follow()] * 20))
    job = world.start(question=SPREAD)
    during(world, "choose", lambda: world.budget.spend(1000.0))
    world.run(job)
    assert world.progress(job)["rounds_ended"] == "budget" and world.planner.asked == []
    assert world.answer(job)["answer_mode"] == "code" and world.answer(job)["check"]["ok"]


def test_the_books_hold_what_was_spent_once() -> None:
    world = World(planner=steady(cost=0.001, FollowUp=[follow()] * 20))
    job = world.finished(question=SPREAD)
    spent = 0.001 * len(world.planner.asked)
    day = world.raw_store.get("u:asha", "budget", iso(NOW)[:10])
    assert spent > 0 and day["usd"] == pytest.approx(spent) and day["long_jobs"] == 1
    assert world.budget.status()["spent_usd"] == 0       # another day than today's clock
    assert world.budget.days[iso(NOW)[:10]]["spent_usd"] == pytest.approx(spent)
    assert world.answer(job)["investigation"]["cost_usd"] == pytest.approx(spent)


# --- what every step asks first ----------------------------------------------------------------------

STEPS = ["start", "choose", "test", "check", "save", "write", "ask"]


@pytest.mark.parametrize("name", STEPS)
def test_a_person_who_loses_the_right_is_stopped_at_the_next_step(name: str) -> None:
    world = World(readers=("sales",))
    job = world.start()
    during(world, name, lambda: world.directory.people.update(asha=frozenset({"other"})))
    ended = world.run(job)
    assert ended.status == "SUCCEEDED" and ended.path[-1] in ("Stopped", "Finished")
    progress = world.progress(job)
    assert progress["status"] == "stopped" and "no longer read" in progress["why"]
    world.now += KEPT_SECONDS
    assert world.view("asha", job).answer is None and world.view("asha", job).tasks == []


def test_a_person_who_was_deleted_is_stopped_even_when_all_may_read() -> None:
    world = World()
    job = world.start()
    during(world, "check", lambda: world.directory.people.pop("asha"))
    world.run(job)
    assert world.progress(job)["status"] == "stopped" and "write" not in steps_done(world)


@pytest.mark.parametrize("name", STEPS[1:-1])       # "ask" comes after the answer: test_long_ends.py
def test_changed_data_stops_the_job_and_nothing_is_mixed(name: str, monkeypatch: Any) -> None:
    world = World()
    job = world.start()
    newer = {**world.bench.version(), "warehouse": "another"}
    during(world, name, lambda: monkeypatch.setattr(benches.Bench, "version", lambda self: newer))
    world.run(job)
    progress = world.progress(job)
    assert progress["status"] == "stopped"
    assert progress["why"].startswith("The data changed while this ran (the sales data)")


def test_data_that_changes_during_a_test_leaves_no_result(monkeypatch: Any) -> None:
    world = World()
    job = world.start()
    real, newer = step.Step.run, {**world.bench.version(), "forecasts": "another"}

    def run(self: Any, *args: Any) -> Any:
        out = real(self, *args)
        if world.invoked[-1]["step"] == "test":
            monkeypatch.setattr(benches.Bench, "version", lambda self: newer)
        return out

    monkeypatch.setattr(step.Step, "run", run)
    world.run(job)
    assert world.progress(job)["status"] == "stopped" and "the forecasts" in world.progress(job)["why"]
    assert not world.bench.ledger.has(world.job(job), "test.1.t1")


def test_a_paused_product_stops_the_job() -> None:
    world = World()
    job = world.start()
    during(world, "check", lambda: setattr(world.bench, "paused", True))
    world.run(job)
    assert world.progress(job)["status"] == "stopped" and "paused" in world.progress(job)["why"]


@pytest.mark.parametrize("name", STEPS)
def test_a_cancel_ends_it_at_the_next_step(name: str) -> None:
    world = World()
    job = world.start()
    during(world, name, lambda: world.desk.cancel(world.caller("asha"), job))
    ended = world.run(job)
    assert ended.status == "SUCCEEDED" and world.progress(job)["status"] == "cancelled"
    assert world.bench.records.locked_by("u:asha") is None


# --- failures ------------------------------------------------------------------------------------------

def test_a_step_that_keeps_failing_ends_the_job_as_failed() -> None:
    world = World()
    job = world.start()
    plain = world.machine.invoke
    world.machine.invoke = lambda p: plain(p) if p["step"] != "save" else 1 / 0
    ended = world.run(job)
    assert (ended.status, ended.error, ended.path[-2:]) == ("FAILED", "LongInvestigationFailed",
                                                            ["Fail", "Failed"])
    assert ended.pause_seconds == 5 + 10 + 20 + 40 + 6 * 60      # minutes, and no pause above one
    assert world.progress(job)["status"] == "failed" and world.bench.records.locked_by("u:asha") is None


def test_one_task_that_keeps_failing_does_not_fail_the_job() -> None:
    world = World()
    job = world.start()
    plain = world.machine.invoke

    def invoke(payload: dict[str, Any]) -> dict[str, Any]:
        if payload.get("task") == "t6":                 # it looks inside United Kingdom, in round 2
            raise MemoryError
        return plain(payload)

    world.machine.invoke = invoke
    world.run(job)
    view = world.view("asha", job)
    assert view.status == "waiting"
    lost = [task for task in view.tasks if task.status == "failed"]
    assert [task.id for task in lost] == ["t6"]
    assert lost[0].note == "Its worker stopped before it was finished."
    assert view.answer.investigation.unfinished == [
        f"Sales analyst ({lost[0].id}): Its worker stopped before it was finished."]
    assert view.answer.investigation.status == "partial"
    assert (view.round, view.rounds_ended) == (3, "goal")       # what it was to measure was chosen again


def test_an_answer_that_fails_its_checks_asks_nobody(monkeypatch: Any) -> None:
    from agentic_reporting.long_investigation import answer
    real = answer.writer.write

    def write(run: Any, found: Any) -> Any:
        out = real(run, found)
        out.check = {"ok": False}
        return out

    monkeypatch.setattr(answer.writer, "write", write)
    world = World()
    job = world.start()
    ended = world.run(job)
    assert ended.status == "FAILED" and world.progress(job)["status"] == "failed"
    assert steps_done(world).count("write") == 1 and "ask" not in steps_done(world)     # not tried again
    assert world.view("asha", job).answer is None


def test_a_number_word_inside_a_quoted_note_is_not_a_figure() -> None:
    """The sample has a data note titled "... booked on one or two days a month"."""
    from agentic_reporting.chat import documents_for
    planner = RoleFake()                                         # no summary: code writes the answer
    world = World(planner=planner, docs=documents_for(AW, "retrieve", planner, "fake"))
    job = world.start(question="Why did total sales fall in December 2013?")
    world.run(job)
    answer = world.answer(job)
    assert '"Reseller orders are booked on one or two days a month"' in answer["text"]
    assert answer["check"]["ok"] and world.progress(job)["status"] == "waiting"


# --- the wait -------------------------------------------------------------------------------------------

def test_a_wait_that_ends_without_a_word_is_expired_and_keeps_no_case() -> None:
    world = World()
    job = world.start()
    world.run(job)
    assert world.progress(job)["waits_until"] == iso(NOW + WAIT)
    world.machine.expire(job)
    ended = world.run(job)
    assert ended.path[-2:] == ["Decided", "Finished"]
    assert world.progress(job)["status"] == "expired" and world.cases.mine("u:asha") == []
    assert world.view("asha", job).answer is None


def test_an_approval_whose_wake_up_was_lost_still_counts_when_the_wait_ends() -> None:
    world = World()
    job = world.start()
    world.run(job)
    world.desk.states = type("Deaf", (), {"answer": lambda *a: False})()
    world.desk.decide(world.caller("ben"), job, "approve")
    assert world.machine.waits(job)
    world.machine.expire(job)
    world.run(job)
    assert world.progress(job)["status"] == "approved" and world.cases.mine("u:asha") == [job]
