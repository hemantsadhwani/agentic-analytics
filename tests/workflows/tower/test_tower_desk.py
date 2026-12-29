"""The work behind the tower's read routes, and the warm-up: who sees which case, and the tiles."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from agentic_reporting.agents.action import desk as action_desk
from agentic_reporting.core.refusals import NotFound
from agentic_reporting.core.store.memory import MemoryStore
from agentic_reporting.workflows.tower import desk, store
from agentic_reporting.workflows.tower.board import Result, Worklog
from agentic_reporting.workflows.tower.caller import Caller
from agentic_reporting.workflows.tower.records import ORG, Case, Decision, Replay, open_case
from agentic_reporting.workflows.tower.sighting import RangeMiss
from agentic_reporting.workflows.tower.views import ReplayStarted

NOW = datetime.now(UTC)
ASHA, NOBODY = Caller("u:asha", approver=True), Caller("")


@pytest.fixture
def state(monkeypatch: pytest.MonkeyPatch) -> MemoryStore:
    memory = MemoryStore()
    monkeypatch.setattr(desk, "_state", lambda: memory)
    monkeypatch.setattr(action_desk, "with_outcome", lambda case: case, raising=False)
    return memory


def put(state: MemoryStore, owner: str, status: str = "open", opened_at: datetime = NOW) -> Case:
    """One stored case of ``owner`` at ``status``."""
    replay = None if owner == ORG else Replay(run=f"r-{owner[2:]}", owner=owner)
    case = open_case(RangeMiss(series="Bikes", month="2013-06", forecast=100, actual=60),
                     trace_id="0123456789abcdef", release="local", opened_at=opened_at, replay=replay)
    case = Case.model_validate({**case.model_dump(), "status": status})
    store.open_once(state, case)
    return case


def test_a_person_sees_the_live_cases_and_their_own_replays(state: MemoryStore) -> None:
    live, mine, other = put(state, ORG), put(state, "u:asha"), put(state, "u:ravi")
    assert {line.id for line in desk.list_cases(ASHA, None).cases} == {live.id, mine.id}
    assert {line.id for line in desk.list_cases(NOBODY, None).cases} == {live.id}
    with pytest.raises(NotFound):
        desk.read_case(ASHA, other.id)
    with pytest.raises(NotFound):
        desk.board(ASHA, other.id)


def test_the_list_can_be_of_one_status(state: MemoryStore) -> None:
    put(state, ORG), put(state, "u:asha", "wait_for_person")
    assert [line.status for line in desk.list_cases(ASHA, "wait_for_person").cases] == ["wait_for_person"]


def test_the_tiles_count_what_the_caller_may_see(state: MemoryStore) -> None:
    yesterday = put(state, ORG, "wait_for_person", NOW - timedelta(days=1))
    running = put(state, "u:asha", "investigate")
    put(state, "u:ravi", "wait_for_person")
    Worklog(state, yesterday).end("propose", Result(cost_usd=0.5))
    log = Worklog(state, running)
    log.begin("investigate", "sales")
    log.end("open", Result(cost_usd=0.01))
    tiles = desk.summary(ASHA)
    assert (tiles.open_cases, tiles.approvals_waiting, tiles.agents_at_work) == (2, 1, 1)
    assert tiles.cost_today_usd == 0.01


def test_a_kept_yes_no_longer_waits_for_a_person(state: MemoryStore) -> None:
    waiting = put(state, "u:asha", "wait_for_person")
    yes = Decision(decision="approve", by="u:asha", at=NOW)
    (before,) = desk.list_cases(ASHA, None).cases
    store.save(state, waiting.changed(decision=yes))
    (after,) = desk.list_cases(ASHA, None).cases
    assert (before.yes_kept, after.yes_kept) == (False, True)
    tiles = desk.summary(ASHA)
    assert (tiles.open_cases, tiles.approvals_waiting) == (1, 0)


def test_the_page_of_a_case_asks_the_action_desk_how_the_ticket_is(state: MemoryStore,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    case = put(state, ORG)
    asked: list[str] = []
    monkeypatch.setattr(action_desk, "with_outcome", lambda one: asked.append(one.id) or one, raising=False)
    assert desk.read_case(NOBODY, case.id) == case
    assert asked == [case.id]


def test_the_warm_up_wakes_both_and_starts_one_replay(monkeypatch: pytest.MonkeyPatch) -> None:
    woken: list[str] = []
    started = ReplayStarted(run_id="r-1", month="2013-06")

    class Button:
        def start(self, owner: str, month: Any, *, keeps_turn: bool) -> ReplayStarted:
            woken.append("replay")
            assert (owner, month, keeps_turn) == ("u:asha", None, True)
            return started
    monkeypatch.setattr(desk, "replays_from_env", Button)
    monkeypatch.setattr(desk, "_wake_graph", lambda: woken.append("graph"))
    monkeypatch.setattr(desk, "_wake_demand_agent", lambda: woken.append("demand agent"))
    assert desk.warm_up(ASHA) == started
    assert sorted(woken) == ["demand agent", "graph", "replay"]


def test_a_graph_that_still_starts_does_not_stop_the_warm_up(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("rdflib")
    from agentic_reporting.data import graphdb

    class Starting:
        def __init__(self, graph_id: str) -> None: ...

        def read(self, query: str) -> None:
            raise graphdb.GraphError("starting")
    monkeypatch.setenv("NEPTUNE_GRAPH_ID", "g-1")
    monkeypatch.setattr(graphdb, "NeptuneBackend", Starting)
    desk._wake_graph()
