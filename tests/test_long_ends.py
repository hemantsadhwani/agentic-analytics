"""After the answer is written (ADR-0049): what still counts, and what happens when the state machine,
the sign-in service or the search index does not answer. Offline, through the deployed definition."""

from __future__ import annotations

from typing import Any

import pytest
from investigate_helpers import AW
from long_helpers import FALL, WAIT, World, remember_queries

from agentic_reporting.long_investigation import bench as benches
from agentic_reporting.long_investigation import here, steps
from agentic_reporting.long_investigation.desk import Refused
from agentic_reporting.long_investigation.forget import MARK, everything
from agentic_reporting.long_investigation.here import LATE_SECONDS, WOKEN_SECONDS
from agentic_reporting.long_investigation.records import AT_THE_WAIT, SAVED, rank
from agentic_reporting.session import forget_everything

pytestmark = [pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite"),
              pytest.mark.filterwarnings("ignore::UserWarning")]


@pytest.fixture(autouse=True, scope="module")
def _quick() -> Any:
    with pytest.MonkeyPatch.context() as patch:
        remember_queries(patch)
        yield


def waiting(world: World, name: str = "asha", question: str = FALL) -> str:
    job = world.start(name, question)
    world.run(job)
    assert world.progress(job, name)["status"] == "waiting"
    return job


def before(world: World, name: str, do: Any) -> None:
    """``do`` happens just before the first step called ``name``."""
    plain, done = world.machine.invoke, []

    def invoke(payload: dict[str, Any]) -> dict[str, Any]:
        if payload["step"] == name and not done:
            done.append(1)
            do()
        return plain(payload)

    world.machine.invoke = invoke


def new_data(world: World, monkeypatch: Any) -> None:
    newer = {**world.bench.version(), "warehouse": "another"}
    monkeypatch.setattr(benches.Bench, "version", lambda self: newer)


# --- a written answer stands -

@pytest.mark.parametrize("what", ["new data", "pause"])
@pytest.mark.parametrize("when", ["ask", "finish"])
def test_new_data_or_a_pause_after_the_answer_takes_nothing_away(
        what: str, when: str, monkeypatch: Any) -> None:
    world = World()
    job = world.start()
    before(world, when, lambda: (new_data(world, monkeypatch) if what == "new data"
                                 else setattr(world.bench, "paused", True)))
    world.run(job)
    world.decide("ben", job, "approve")
    view = world.view("asha", job)
    assert view.status == "approved" and view.answer is not None
    assert world.cases.mine("u:asha") == [job]
    # it says on which data it was made: there may be more by the time it is approved
    assert "Made on data complete to 29 November 2013." in view.answer.text


def test_an_end_of_the_wait_after_new_data_is_an_end_of_the_wait(monkeypatch: Any) -> None:
    world = World()
    job = waiting(world)
    new_data(world, monkeypatch)
    world.machine.expire(job)
    world.run(job)
    assert world.progress(job)["status"] == "expired"


def test_a_right_lost_during_the_wait_still_stops_it() -> None:
    world = World(readers=("sales",))
    job = waiting(world)
    world.directory.people["asha"] = frozenset()
    world.decide("ben", job, "approve")
    assert world.progress(job)["status"] == "stopped" and world.cases.mine("u:asha") == []


# --- "forget everything" while a job is not done -

@pytest.mark.parametrize("when", ["running", "waiting", "decided"])
def test_forget_everything_holds_for_a_job_that_is_not_done(when: str) -> None:
    world = World()
    job = world.start()
    if when != "running":
        world.run(job)
    if when == "decided":
        world.desk.decide(world.caller("ben"), job, "approve")
    forget_everything(world.raw_store, "u:asha", "", world.cases)
    world.now += 60
    world.run(job)
    if when != "decided":
        world.decide("ben", job, "approve")
    world.run(job)
    assert world.progress(job)["status"] == "approved"                  # the answer stands
    assert world.cases.mine("u:asha") == [] and world.vectors._rows == {}
    assert world.raw_store.get("org", "past_case", job) is None
    later = world.finished("asha")                                      # asked after it: remembered again
    assert world.cases.mine("u:asha") == [later]


def test_forget_everything_at_the_moment_a_case_is_saved() -> None:
    world = World()
    job = waiting(world)
    real = world.cases.save

    def save(case: Any) -> None:
        real(case)
        everything(world.raw_store, "u:asha", world.now)                # rows only: no search at hand

    world.cases.save = save
    world.decide("ben", job, "approve")
    assert world.cases.mine("u:asha") == [] and world.vectors._rows == {}


def test_forget_everything_works_while_the_feature_is_off() -> None:
    world = World()
    job, other = world.finished("asha"), world.finished("ben", approver="dina")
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


# --- a wake-up that does not come -

class Deaf:
    """Step Functions says no, or does not answer."""
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    def answer(self, *_: Any) -> bool:
        if self.error:
            raise self.error
        return False


@pytest.mark.parametrize("states", [Deaf(), Deaf(ConnectionError("no answer"))])
@pytest.mark.parametrize(("what", "status"), [("approve", "approved"), ("reject", "rejected")])
def test_a_job_that_cannot_be_woken_is_finished_here_and_once(states: Any, what: str, status: str) -> None:
    world = World()
    job = waiting(world)
    real, world.desk.states = world.desk.states, states
    view = world.desk.decide(world.caller("ben"), job, what)
    assert view.status == status
    assert world.cases.mine("u:asha") == ([job] if what == "approve" else [])
    assert world.desk.list(world.caller("dina")).to_decide == []
    kept = world.everything()
    world.desk.states = real                          # the execution wakes after all, when its wait is over
    world.now += WAIT
    world.machine.expire(job)
    assert world.run(job).status == "SUCCEEDED"
    assert world.everything() == kept


def test_a_decision_whose_worker_died_is_done_at_the_next_look() -> None:
    world = World()
    job = waiting(world)
    world.bench.records.say(world.job(job), "approve", "ben", "Ben")    # and then nothing: no wake-up
    assert world.view("asha", job).status == "waiting"
    world.now += WOKEN_SECONDS + 1
    assert world.view("asha", job).status == "approved" and world.cases.mine("u:asha") == [job]


def test_a_wait_that_nobody_ends_is_ended_at_the_next_look() -> None:
    """Its execution was stopped by an operator, and nobody decided."""
    world = World()
    job = waiting(world)
    world.machine.stop(job)
    world.now += WAIT + LATE_SECONDS - 1
    assert world.view("asha", job).status == "waiting"
    world.now += 2
    listed = world.desk.list(world.caller("ben"))
    assert listed.to_decide == [] and world.view("asha", job).status == "expired"


@pytest.mark.parametrize("what", ["approve", "reject"])
def test_a_decision_after_the_end_of_the_wait_comes_too_late(what: str) -> None:
    """Its execution was stopped, so nobody ended the wait; the first click after it must not count."""
    world = World()
    job = waiting(world)
    world.machine.stop(job)
    world.now += WAIT - 1
    assert world.view("ben", job).can_decide
    world.now += 1
    assert not world.view("ben", job).can_decide
    with pytest.raises(Refused, match="The wait is over"):
        world.desk.decide(world.caller("ben"), job, what)
    assert world.view("asha", job).status == "expired" and world.cases.mine("u:asha") == []


def test_a_decision_in_time_may_be_sent_again_after_the_end_of_the_wait() -> None:
    world = World()
    job = waiting(world)
    world.bench.records.say(world.job(job), "approve", "ben", "Ben")
    world.now += WAIT
    assert world.desk.decide(world.caller("ben"), job, "approve").status == "waiting"     # woken now
    world.run(job)
    assert world.progress(job)["status"] == "approved"


# --- what a list may do ----------------------------------------------------------------------------------

def decided_but_not_done(world: World, how_many: int = 3) -> list[str]:
    jobs = [waiting(world) for _ in range(how_many)]
    for job in jobs:
        world.bench.records.say(world.job(job), "approve", "ben", "Ben")
    world.now += WOKEN_SECONDS + 1
    return jobs


def test_a_list_never_waits_for_the_search_index() -> None:
    world = World()
    jobs = decided_but_not_done(world)
    asked: list[str] = []
    real, world.vectors.put_vectors = world.vectors.put_vectors, lambda **_: asked.append("put") or 1 / 0
    listed = world.desk.list(world.caller("asha"))
    assert [job.status for job in listed.jobs] == ["approved"] * 3 and asked == []
    world.vectors.put_vectors = real
    world.now += WOKEN_SECONDS + 1
    world.desk.list(world.caller("asha"))
    assert world.vectors._rows == {}
    world.view("asha", jobs[0])                          # the view of one job keeps that job's case
    assert set(world.vectors._rows) == {jobs[0]}


def test_a_list_stops_settling_at_the_first_failure() -> None:
    world = World()
    decided_but_not_done(world)
    real, asked = world.directory.groups, []

    def groups(person: Any) -> Any:
        if person.user_id == "asha":
            asked.append(1)
            raise ConnectionError("TooManyRequestsException")
        return real(person)

    world.directory.groups = groups
    assert len(world.desk.list(world.caller("ben")).to_decide) == 3
    assert len(asked) == 1


def test_a_list_stops_settling_after_a_short_time(monkeypatch: Any) -> None:
    world = World()
    decided_but_not_done(world)
    seconds = iter(range(0, 1_000, 2))                   # each look at the watch is 2 seconds later
    monkeypatch.setattr(here, "monotonic", lambda: next(seconds))
    listed = world.desk.list(world.caller("asha"))
    assert sorted(job.status for job in listed.jobs) == ["approved", "waiting", "waiting"]


def test_a_cancel_stands_when_step_functions_does_not_answer() -> None:
    world = World()
    job = waiting(world)
    world.desk.states = Deaf(ConnectionError("no answer"))
    assert world.desk.cancel(world.caller("asha"), job).status == "cancelled"


def test_a_decision_is_kept_when_nothing_answers_at_all() -> None:
    world = World()
    job = waiting(world)
    world.desk.states = Deaf()
    real, asked = world.directory.groups, []

    def groups(person: Any) -> Any:                     # it knows the approver, and then it is down
        asked.append(person.user_id)
        if person.user_id == "asha" and len(asked) < 3:
            raise ConnectionError("TooManyRequestsException")
        return real(person)

    world.directory.groups = groups
    view = world.desk.decide(world.caller("ben"), job, "approve")
    assert (view.status, view.decision.what) == ("waiting", "approve")
    world.now += WOKEN_SECONDS + 1
    assert world.view("asha", job).status == "approved"


# --- an outage -

def fails_for(world: World, calls: int, after: str) -> list[int]:
    """The sign-in service does not answer ``calls`` times, once step ``after`` has begun."""
    real, failed = world.directory.groups, []

    def groups(person: Any) -> Any:
        if world.invoked and world.invoked[-1]["step"] == after and len(failed) < calls:
            failed.append(1)
            raise ConnectionError("TooManyRequestsException")
        return real(person)

    world.directory.groups = groups
    return failed


@pytest.mark.parametrize("step", ["save", "finish"])
def test_a_service_that_is_down_for_minutes_costs_no_job(step: str) -> None:
    world = World()
    job = world.start()
    failed = fails_for(world, 8, step)
    world.run(job)
    if step == "finish":
        world.desk.decide(world.caller("ben"), job, "approve")
    ended = world.run(job)
    assert len(failed) == 8 and ended.pause_seconds == 5 + 10 + 20 + 40 + 4 * 60
    assert world.progress(job)["status"] == ("approved" if step == "finish" else "waiting")


def test_an_outage_longer_than_the_retries_takes_no_approval_away() -> None:
    world = World()
    job = waiting(world)
    fails_for(world, 11, "finish")
    ended = world.decide("ben", job, "approve")
    assert (ended.status, ended.path[-1]) == ("FAILED", "Failed")           # which rings the alarm
    assert world.view("asha", job).answer is not None
    world.now += WOKEN_SECONDS + 1
    assert world.view("asha", job).status == "approved" and world.cases.mine("u:asha") == [job]


def test_an_approval_survives_a_search_index_that_is_down() -> None:
    world = World()
    job = waiting(world)
    real, world.vectors.put_vectors = world.vectors.put_vectors, lambda **_: 1 / 0
    ended = world.decide("ben", job, "approve")
    assert (ended.status, ended.error) == ("FAILED", "PastCaseNotKept")     # the alarm, not the job
    view = world.view("asha", job)
    assert view.status == "approved" and view.answer is not None
    assert world.bench.records.case_is_due(world.job(job))
    world.vectors.put_vectors = real
    world.now += WOKEN_SECONDS + 1
    world.view("asha", job)
    assert set(world.vectors._rows) == {job} and not world.bench.records.case_is_due(world.job(job))


def test_the_case_is_tried_again_on_its_own() -> None:
    world = World()
    job = waiting(world)
    real, failed = world.vectors.put_vectors, []

    def put(**named: Any) -> Any:
        if len(failed) < 3:
            failed.append(world.progress(job)["status"])
            raise ConnectionError("s3vectors")
        return real(**named)

    world.vectors.put_vectors = put
    ended = world.decide("ben", job, "approve")
    assert ended.status == "SUCCEEDED" and failed == ["approved"] * 3 and set(world.vectors._rows) == {job}


def test_a_deleted_case_does_not_come_back_with_a_second_finish(monkeypatch: Any) -> None:
    """The API finishes the job and keeps its case while a step ``finish`` is at work; the case is deleted
    before that step goes on."""
    world = World()
    job = waiting(world)
    real = steps.STEPS["finish"]

    def slow_finish(step: Any, number: int, event: dict[str, Any]) -> dict[str, Any]:
        monkeypatch.setitem(steps.STEPS, "finish", real)
        here.finish(world.desk.bench, world.job(job))
        assert world.cases.mine("u:asha") == [job]
        world.desk.delete_case(world.caller("asha"), job)
        return real(step, number, event)

    monkeypatch.setitem(steps.STEPS, "finish", slow_finish)
    ended = world.decide("ben", job, "approve")
    assert ended.status == "SUCCEEDED" and world.progress(job)["status"] == "approved"
    assert world.cases.mine("u:asha") == [] and world.vectors._rows == {}


# --- money of an attempt that left no result --------------------------------------------------------------

def test_the_money_of_an_attempt_whose_result_could_not_be_kept_is_in_the_books(monkeypatch: Any) -> None:
    world = World()
    job = world.start()
    before(world, "write", lambda: monkeypatch.setattr(
        world.raw_store, "put", failing_put(world.raw_store.put, times=3)))
    world.run(job)
    assert world.progress(job)["status"] == "waiting"
    paid = 0.0004 * len(world.planner.asked)
    day = world.raw_store.get("u:asha", "budget", "2027-01-15")
    everybody = sum(counts["spent_usd"] for counts in world.budget.days.values())
    assert day["usd"] == pytest.approx(paid) and everybody == pytest.approx(paid)
    assert world.answer(job)["investigation"]["cost_usd"] == pytest.approx(paid - 3 * 0.0004)


def test_the_money_of_an_attempt_that_the_data_overtook_is_in_the_books(monkeypatch: Any) -> None:
    world = World()
    job = world.start()
    old, looks = world.bench.version(), []

    def version(self: Any) -> dict[str, str]:            # the same when "write" begins, another when it ends
        looks.append(1)
        return old if len(looks) == 1 else {**old, "warehouse": "another"}

    before(world, "write", lambda: monkeypatch.setattr(benches.Bench, "version", version))
    world.run(job)
    assert world.progress(job)["status"] == "stopped" and world.planner.asked == ["Summary"]
    assert world.raw_store.get("u:asha", "budget", "2027-01-15")["usd"] == pytest.approx(0.0004)
    assert sum(counts["spent_usd"] for counts in world.budget.days.values()) == pytest.approx(0.0004)


def failing_put(real: Any, times: int) -> Any:
    failed: list[int] = []

    def put(owner: str, kind: str, *rest: Any) -> bool:
        if kind == "long_step" and len(failed) < times:
            failed.append(1)
            raise ConnectionError("the table did not answer")
        return real(owner, kind, *rest)
    return put


# --- forward only -

def test_a_late_step_that_looked_long_ago_moves_nothing_back() -> None:
    """It read the progress before the job went on, and writes after it."""
    world = World()
    job = world.start()
    old: list[dict[str, Any]] = []
    plain = world.machine.invoke

    def invoke(payload: dict[str, Any]) -> dict[str, Any]:
        if payload["step"] == "save":
            old.append(world.progress(job))
        return plain(payload)

    world.machine.invoke = invoke
    world.run(job)
    records, real = world.bench.records, world.bench.records.progress
    now = real(world.job(job))
    records.progress = lambda job_: old[-1]
    records.advance(world.job(job), rank(2, SAVED), doing="write", status="running")
    records.progress = real
    assert world.progress(job) == now and now["rank"] == AT_THE_WAIT
    assert world.desk.view(world.caller("ben"), job).can_decide


def test_an_old_waiting_job_stays_on_the_approvers_list() -> None:
    world = World()
    old = waiting(world)
    for number in range(250):
        done = world.job(old).model_copy(update={"id": f"long-9{number:04d}"})
        world.bench.records.create(done)
        world.bench.records.wait(done, "token", world.progress(old)["waits_until"])
        world.bench.records.end(done, "approved")
    assert [job.id for job in world.desk.list(world.caller("ben")).to_decide] == [old]
    assert world.view("ben", "long-90001").status == "approved"           # who decided can still open it


def test_a_job_that_ends_while_it_begins_to_wait_is_on_no_list() -> None:
    world = World()
    job = world.start()
    records, real = world.bench.records, world.bench.records.advance

    def advance(job_: Any, at: int, **changes: Any) -> Any:
        if at == AT_THE_WAIT:
            records.advance = real
            records.end(job_, "cancelled")
        return real(job_, at, **changes)

    records.advance = advance
    world.run(job)
    assert world.progress(job)["status"] == "cancelled"
    assert records.waiting() == [] and records.token(world.job(job)) is None


