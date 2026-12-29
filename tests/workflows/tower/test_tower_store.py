"""Cases in the state store: written once, only forward, each under its owner."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from agentic_reporting.core.store.memory import MemoryStore
from agentic_reporting.workflows.tower import store
from agentic_reporting.workflows.tower.records import Case, Decision, Finding, Replay, Ticket, open_case
from agentic_reporting.workflows.tower.sighting import RangeMiss

ASHA = "u:asha"
NOW = datetime.now(UTC)
FINDING = Finding(sentences=["Sales fell."])
YES = Decision(decision="approve", by=ASHA, at=NOW)


def a_case(series: str = "Bikes", opened_at: datetime = NOW, run: str = "r-1", actual: float = 60) -> Case:
    """A replay case of Asha; a live one when ``run`` is empty."""
    return open_case(RangeMiss(series=series, month="2013-06", forecast=100, actual=actual),
                     trace_id="0123456789abcdef", release="local", opened_at=opened_at,
                     replay=Replay(run=run, owner=ASHA) if run else None)


@pytest.fixture
def state() -> MemoryStore:
    return MemoryStore()


def test_a_case_is_opened_once_and_the_first_one_is_kept(state: MemoryStore) -> None:
    first = a_case()
    assert store.open_once(state, first)
    assert not store.open_once(state, a_case(opened_at=NOW + timedelta(hours=1)))
    assert store.read(state, ASHA, first.id) == first


def test_a_case_is_found_under_its_owner_only(state: MemoryStore) -> None:
    case = a_case()
    store.open_once(state, case)
    assert store.owner_of(state, case.id) == ASHA
    assert store.read(state, "u:ravi", case.id) is None
    assert store.owner_of(state, "C-0000000000") is None


def test_a_slow_worker_cannot_undo_what_happened_meanwhile(state: MemoryStore) -> None:
    case = a_case().changed(status="investigate")
    store.open_once(state, case)
    dismissed = case.changed(status="close", closed_as="dismissed")
    assert store.save(state, dismissed)
    assert not store.save(state, case.changed(finding=FINDING))
    assert store.read(state, ASHA, case.id) == dismissed


def test_a_case_can_gain_a_part_at_the_same_step(state: MemoryStore) -> None:
    case = a_case().changed(status="investigate")
    store.open_once(state, case)
    assert store.save(state, case.changed(finding=FINDING))
    assert store.read(state, ASHA, case.id).finding == FINDING


def test_a_closed_ticket_and_then_its_outcome_are_kept(state: MemoryStore) -> None:
    waiting = Case.model_validate({**a_case().model_dump(), "status": "wait_for_person", "decision": YES})
    ticket = Ticket(id="SCT-1", backend="jira", url="https://example.atlassian.net/browse/SCT-1")
    done = waiting.changed(status="close", closed_as="ticket_opened", ticket=ticket)
    store.open_once(state, done)
    shut = done.changed(ticket={**ticket.model_dump(), "status": "closed"})
    assert store.save(state, shut)
    assert store.save(state, shut.changed(outcome="cause_confirmed"))


def test_an_undecided_case_past_its_time_reads_as_not_decided(state: MemoryStore) -> None:
    old = a_case(opened_at=NOW - timedelta(days=31), run="")
    store.open_once(state, old)
    read = store.read(state, "org", old.id)
    assert (read.status, read.closed_as) == ("close", "not_decided")


def test_a_decided_case_past_its_time_stays_as_it_is(state: MemoryStore) -> None:
    old = a_case(opened_at=NOW - timedelta(days=31), run="")
    decided = Case.model_validate({**old.model_dump(), "status": "act", "decision": YES})
    store.open_once(state, decided)
    assert store.read(state, "org", old.id).status == "act"


def test_a_replay_case_is_deleted_after_seven_days_and_a_live_one_never() -> None:
    clock = [NOW.timestamp()]
    state = MemoryStore(clock=lambda: clock[0])
    store.open_once(state, a_case())
    store.open_once(state, a_case(run=""))
    clock[0] += 7 * 86400
    assert store.cases_of(state, ASHA) == []
    assert len(state.query("org", store.KIND)) == 1


def test_the_newest_run_comes_first_and_in_it_the_biggest_miss(state: MemoryStore) -> None:
    later = NOW + timedelta(minutes=1)
    for case in (a_case("Bikes"), a_case("Clothing", later, "r-2", 90), a_case("total", later, "r-2", 10)):
        store.open_once(state, case)
    assert [case.series for case in store.cases_of(state, ASHA)] == ["total", "Clothing", "Bikes"]


def test_every_case_is_listed_when_there_are_more_than_one_page(state: MemoryStore) -> None:
    for number in range(205):
        store.open_once(state, a_case(run=f"r-{number}"))
    assert len(store.cases_of(state, ASHA)) == 205
