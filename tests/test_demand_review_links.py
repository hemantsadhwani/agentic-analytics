"""The sales assistant's own record of each review (agentic_reporting/core/demand_review/links.py).

Lookup by series and month; a finished review served with no call to the agent; an open one
read again at most every 2 seconds; 90 days; no token of any kind in a record.
"""

from __future__ import annotations

import json

from test_demand_review_fake import PLANNER, FakeAgent, agent_for, user_token

from agentic_reporting.core.demand_review import ReviewAsk, Reviews
from agentic_reporting.core.demand_review.links import AT_KIND, KIND, TTL_DAYS
from agentic_reporting.core.demand_review.views import Viewer
from agentic_reporting.core.store.memory import MemoryStore


class Clock:
    def __init__(self) -> None:
        self.t = 1_800_000_000.0

    def __call__(self) -> float:
        return self.t


def setup() -> tuple[FakeAgent, Reviews, MemoryStore, Clock]:
    clock = Clock()
    fake = FakeAgent()
    store = MemoryStore(clock=clock)
    return fake, Reviews(agent_for(fake, clock), store, clock), store, clock


def reads(fake: FakeAgent) -> int:
    return sum(1 for c in fake.agent_calls() if c["method"] == "GET" and "/tasks/" in c["url"])


def test_lookup_by_series_and_month() -> None:
    fake, reviews, store, _ = setup()
    asha = Viewer("asha")
    v = reviews.open(asha, user_token("asha"), ReviewAsk("total", "2013-06", "inv-1"))
    assert reviews.find("total", "2013-06", Viewer()).id == v.id
    assert reviews.find("total", "2013-07", Viewer()) is None
    assert reviews.find("Bikes", "2013-06", Viewer()) is None
    assert store.get("org", AT_KIND, "2013-06|total") == {"task_id": v.id}
    rec = store.get("org", KIND, v.id)
    assert {"task_id", "series_id", "period", "trace_id", "investigation_id", "state", "view",
            "created_at", "updated_at"} <= set(rec)
    assert rec["investigation_id"] == "inv-1" and rec["state"] == "submitted"


def test_an_open_review_is_read_again_at_most_every_2_seconds() -> None:
    fake, reviews, _, clock = setup()
    v = reviews.open(Viewer("asha"), user_token("asha"), ReviewAsk("total", "2013-06"))
    for _ in range(5):
        reviews.find("total", "2013-06", Viewer())
        reviews.one(v.id, Viewer())
    assert reads(fake) == 0                          # the open itself was just read
    clock.t += 2.1
    assert reviews.find("total", "2013-06", Viewer()).state == "working"
    for _ in range(5):
        reviews.one(v.id, Viewer())
    assert reads(fake) == 1
    clock.t += 2.1
    assert reviews.one(v.id, Viewer()).state == "input_required"
    assert reads(fake) == 2


def test_a_finished_review_is_served_with_no_call() -> None:
    fake, reviews, _, clock = setup()
    v = reviews.open(Viewer("asha"), user_token("asha"), ReviewAsk("total", "2013-06"))
    for _ in range(2):
        clock.t += 3
        reviews.one(v.id, Viewer())
    done = reviews.decide(Viewer("ravi", True), user_token("ravi", [PLANNER]), v.id, "approve", "ok")
    assert done.state == "completed"
    before = len(fake.calls)
    for _ in range(3):
        clock.t += 60
        assert reviews.one(v.id, Viewer()).state == "completed"
        assert reviews.find("total", "2013-06", Viewer()).sign_off.decision == "approve"
        reviews.recent(Viewer())
    assert len(fake.calls) == before


def test_recent_comes_from_the_records_only_newest_first() -> None:
    fake, reviews, _, clock = setup()
    ids = []
    for m in ("2013-04", "2013-05", "2013-06"):
        clock.t += 10
        ids.append(reviews.open(Viewer("asha"), user_token("asha"), ReviewAsk("total", m)).id)
    before = len(fake.calls)
    assert [v.id for v in reviews.recent(Viewer())] == ids[::-1]
    assert len(fake.calls) == before


def test_records_live_90_days_and_hold_no_token() -> None:
    fake, reviews, store, clock = setup()
    asha_t = user_token("asha")
    v = reviews.open(Viewer("asha"), asha_t, ReviewAsk("total", "2013-06"))
    text = json.dumps([v[0] for v in store._items.values()])
    for secret in [asha_t, *fake.issued]:
        assert secret not in text
    clock.t += TTL_DAYS * 86400 - 1
    assert store.get("org", KIND, v.id) is not None
    clock.t += 2
    assert store.get("org", KIND, v.id) is None


def test_an_unreachable_agent_leaves_the_last_view_standing() -> None:
    fake, reviews, _, clock = setup()
    v = reviews.open(Viewer("asha"), user_token("asha"), ReviewAsk("total", "2013-06"))
    clock.t += 3
    fake.connect_failures = 5
    assert reviews.one(v.id, Viewer()).state == "submitted"
