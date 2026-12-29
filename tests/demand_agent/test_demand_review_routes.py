"""The review routes of the agent service (ADR-0036), through FastAPI, against the fake agent.

Every route; the feature-off path (``available: false`` and zero calls of any kind); a card
that fails its pin; ask, follow a duplicate, a refusal that arrives late; "Run again"
(``again``) on a running, a completed and a waiting review; the per-user daily cap, a run
again included; the agent's 403 passed through with its code; 409 on a finished review; health (no
network); the user token passed exactly as verified, only where required, and never stored or
printed; no provider built and the chat core never touched on these routes.
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
import pytest

pytest.importorskip("fastapi")
jwt = pytest.importorskip("jwt")
pytest.importorskip("cryptography")

from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from test_demand_review_fake import PLANNER, SECRET, FakeAgent, agent_for, card  # noqa: E402

from agentic_reporting.api import service  # noqa: E402
from agentic_reporting.core.demand_review import Reviews  # noqa: E402
from agentic_reporting.core.store.memory import MemoryStore  # noqa: E402
from agentic_reporting.core.tokens import TokenVerifier  # noqa: E402

ISSUER, CLIENT = "https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_TEST", "webclient"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ASHA, RAVI, MEENA = "a1b2c3d4-asha", "e5f6a7b8-ravi", "c9d0e1f2-meena"


def token(sub: str, groups: list[str] | None = None) -> str:
    now = int(time.time())
    return jwt.encode({"sub": sub, "iss": ISSUER, "client_id": CLIENT, "token_use": "access",
                       "iat": now, "exp": now + 3600, "username": sub.split("-")[1],
                       "cognito:groups": groups or []}, KEY, algorithm="RS256", headers={"kid": "t"})


ASHA_T = token(ASHA, [PLANNER])                 # a planner who asks: may not sign her own
RAVI_T = token(RAVI, [PLANNER])                 # a planner
MEENA_T = token(MEENA, ["approver"])            # signed in, not a planner


class Clock:
    def __init__(self) -> None:
        self.t = 1_800_000_000.0

    def __call__(self) -> float:
        return self.t


class NoCore:
    """The chat core: only health may be asked; anything else fails the test."""

    def health(self) -> tuple[int, dict[str, Any]]:
        return 200, {"ok": True, "enabled": True}

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"the review routes touched the chat core ({name})")


@pytest.fixture(autouse=True)
def no_provider(monkeypatch):
    """No model on these routes: building a provider fails the test."""
    from agentic_reporting.core.providers import router

    def boom(*a: Any, **k: Any) -> Any:
        raise AssertionError("a provider was built on a review route")
    monkeypatch.setattr(router, "get_provider", boom)
    monkeypatch.delenv("ORIGIN_SECRET", raising=False)


@pytest.fixture
def world():
    clock = Clock()
    fake = FakeAgent()
    store = MemoryStore(clock=clock)
    reviews = Reviews(agent_for(fake, clock), store, clock)
    verifier = TokenVerifier(ISSUER, CLIENT, key_for=lambda _t: KEY.public_key())
    api = service.create_app(get_app=NoCore, get_web=lambda: None, verifier=verifier,
                             get_reviews=lambda: reviews)
    with TestClient(api) as c:
        yield c, fake, store, clock, reviews


def as_(t: str | None) -> dict[str, str]:
    return {"authorization": f"Bearer {t}"} if t else {}


def open_(c: TestClient, who: str = ASHA_T, series: str = "total", period: str = "2013-06", **kw: Any):
    return c.post("/api/me/reviews", headers=as_(who),
                  json={"series_id": series, "period": period, **kw})


def to_waiting(c: TestClient, clock: Clock, rid: str) -> dict[str, Any]:
    for _ in range(2):
        clock.t += 2.5
        body = c.get(f"/api/reviews/{rid}").json()
    assert body["review"]["state"] == "input_required"
    return body


# --- off, and not available -------------------------------------------------------------------

@pytest.mark.parametrize("value", [None, "0", "true", "yes", ""])
def test_feature_off_says_not_available_and_calls_nothing(monkeypatch, value) -> None:
    for k in ("DEMAND_AGENT_URL", "DEMAND_TOKEN_URL", "DEMAND_CLIENT_ID", "DEMAND_CLIENT_SECRET",
              "DEMAND_RESOURCE"):
        monkeypatch.setenv(k, "https://agent.example" if k.endswith("URL") else "x")
    if value is None:
        monkeypatch.delenv("DEMAND_ENABLED", raising=False)
    else:
        monkeypatch.setenv("DEMAND_ENABLED", value)

    def no_network(*a: Any, **k: Any) -> Any:
        raise AssertionError("a network call while the feature is off")
    monkeypatch.setattr(httpx.Client, "send", no_network)
    verifier = TokenVerifier(ISSUER, CLIENT, key_for=lambda _t: KEY.public_key())
    with TestClient(service.create_app(get_app=NoCore, get_web=lambda: None, verifier=verifier)) as c:
        assert c.get("/api/reviews", params={"series_id": "total", "period": "2013-06"}).json() == \
            {"available": False, "review": None}
        assert c.get("/api/reviews").json() == {"available": False, "reviews": []}
        assert c.get("/api/reviews/abc").json() == {"available": False, "review": None}
        mine = c.get("/api/me/reviews/abc", headers=as_(ASHA_T)).json()
        assert mine == {"available": False, "review": None}
        r = open_(c)
        assert r.status_code == 503 and r.json()["error"] == "not_set_up"
        r = c.post("/api/me/reviews/abc/decision", headers=as_(RAVI_T), json={"decision": "approve"})
        assert r.status_code == 503
        assert c.get("/api/health").json()["demand"] == {"enabled": False, "agent": "agent.example",
                                                         "card_ok": None}


def test_a_card_that_fails_its_pin_makes_it_unavailable(world) -> None:
    c, fake, *_ = world
    fake.card_body = card(url="https://other.example/a2a/rest")
    assert c.get("/api/reviews", params={"series_id": "total", "period": "2013-06"}).json() == \
        {"available": False, "review": None}
    assert open_(c).status_code == 503
    assert [x["url"] for x in fake.calls] == ["https://agent.example/.well-known/agent-card.json"]
    assert c.get("/api/health").json()["demand"]["card_ok"] is False


def test_health_reports_the_host_and_makes_no_call(world) -> None:
    c, fake, *_ = world
    assert c.get("/api/health").json()["demand"] == {"enabled": True, "agent": "agent.example",
                                                     "card_ok": None}
    assert fake.calls == []
    c.get("/api/reviews")
    assert c.get("/api/health").json()["demand"]["card_ok"] is True


# --- the whole story --------------------------------------------------------------------------

def test_ask_watch_and_sign_off(world) -> None:
    c, fake, store, clock, _ = world
    q = {"series_id": "total", "period": "2013-06"}
    assert c.get("/api/reviews", params=q).json() == {"available": True, "review": None}
    assert open_(c, who=None).status_code == 401
    r = open_(c, investigation_id="inv-20261216T005257Z-de344010")
    assert r.status_code == 202
    v = r.json()["review"]
    rid = v["id"]
    assert v["state"] == "submitted" and v["requested_by_you"] is True
    assert v["agent"] == {"name": "demand-planning-agent", "protocol": "A2A 1.0", "binding": "HTTP+JSON",
                          "card_url": "https://agent.example/.well-known/agent-card.json", "task_id": rid}
    sent = [x for x in fake.agent_calls() if x["method"] == "POST"][0]
    assert sent["headers"]["x-user-authorization"] == f"Bearer {ASHA_T}"   # exactly as verified
    data = sent["body"]["message"]["parts"][0]["data"]
    assert data == {"kind": "forecast_review_request", "version": 1, "seriesId": "total",
                    "period": "2013-06", "traceId": v["trace_id"],          # camelCase on the wire
                    "investigationId": "inv-20261216T005257Z-de344010"}

    clock.t += 2.5
    w = c.get("/api/reviews", params=q).json()["review"]
    assert w["state"] == "working" and w["status_text"] == "Re-testing model 3 of 8: auto_ets"
    assert w["requested_by_you"] is False                     # a visitor

    clock.t += 2.5
    mine = c.get(f"/api/me/reviews/{rid}", headers=as_(ASHA_T)).json()["review"]
    assert mine["state"] == "input_required" and mine["requested_by_you"] is True
    assert (mine["can_sign"], mine["sign_block"]) == (False, "four_eyes")
    meena = c.get("/api/me/reviews", params=q, headers=as_(MEENA_T)).json()["review"]
    assert (meena["can_sign"], meena["sign_block"]) == (False, "not_a_planner")
    ravi = c.get(f"/api/me/reviews/{rid}", headers=as_(RAVI_T)).json()["review"]
    assert (ravi["can_sign"], ravi["sign_block"]) == (True, "")
    public = c.get(f"/api/reviews/{rid}").json()["review"]
    assert (public["can_sign"], public["sign_block"]) == (False, "sign_in")
    assert public["verdict"]["verdict"] == "watch" and public["verdict"]["champion"] == "auto_arima"
    assert "requested_by" not in public["verdict"]

    r = c.post(f"/api/me/reviews/{rid}/decision", headers=as_(RAVI_T),
               json={"decision": "approve", "comment": "Agreed: watch July."})
    assert r.status_code == 200
    done = r.json()["review"]
    assert done["state"] == "completed" and done["sign_off"]["by_you"] is True
    assert done["sign_off"]["decision"] == "approve" and done["sign_off"]["comment"] == "Agreed: watch July."
    dec = [x for x in fake.agent_calls() if x["method"] == "POST"][-1]
    assert dec["headers"]["x-user-authorization"] == f"Bearer {RAVI_T}"
    seen = c.get(f"/api/reviews/{rid}").json()["review"]
    assert seen["sign_off"]["by_you"] is False

    listed = c.get("/api/reviews").json()
    assert listed["available"] is True and [x["id"] for x in listed["reviews"]] == [rid]

    for body in (r.json(), seen, listed, mine, ravi, public):
        text = json.dumps(body)
        assert ASHA not in text and RAVI not in text and MEENA not in text


def test_the_agents_403_passes_through_with_its_code(world) -> None:
    c, fake, _, clock, _ = world
    rid = open_(c).json()["review"]["id"]
    to_waiting(c, clock, rid)
    r = c.post(f"/api/me/reviews/{rid}/decision", headers=as_(MEENA_T), json={"decision": "approve"})
    assert r.status_code == 403 and r.json() == {"error": "not_a_planner",
                                                 "message": "Only a demand planner can sign a review."}
    r = c.post(f"/api/me/reviews/{rid}/decision", headers=as_(ASHA_T), json={"decision": "decline"})
    assert r.status_code == 403 and r.json() == {
        "error": "four_eyes", "message": "You asked for this review, so another person must sign it."}
    assert c.post(f"/api/me/reviews/{rid}/decision", headers=as_(RAVI_T),
                  json={"decision": "decline", "comment": "Not yet."}).status_code == 200
    r = c.post(f"/api/me/reviews/{rid}/decision", headers=as_(RAVI_T), json={"decision": "approve"})
    assert r.status_code == 409 and r.json()["error"] == "finished"


def test_bad_input_and_unknown_ids(world) -> None:
    c, *_ = world
    assert open_(c, period="2013-13").status_code == 400
    assert open_(c, series="a#b").status_code == 400
    assert open_(c, investigation_id="x" * 65).status_code == 400
    assert c.get("/api/reviews", params={"series_id": "total"}).status_code == 400
    assert c.get("/api/reviews", params={"series_id": "total", "period": "June"}).status_code == 400
    assert c.get("/api/reviews/nope").status_code == 404
    assert c.get("/api/reviews/..%2F..%2Fetc").status_code == 404
    r = c.post("/api/me/reviews/nope/decision", headers=as_(RAVI_T), json={"decision": "approve"})
    assert r.status_code == 404 and r.json()["error"] == "not_found"
    r = c.post("/api/me/reviews/nope/decision", headers=as_(RAVI_T), json={"decision": "maybe"})
    assert r.status_code == 400
    assert c.post("/api/me/reviews/x/decision", json={"decision": "approve"}).status_code == 401


def test_a_review_we_already_know_is_returned_not_asked_again(world) -> None:
    c, fake, *_ = world
    a = open_(c).json()["review"]["id"]
    posts = sum(1 for x in fake.agent_calls() if x["method"] == "POST")
    b = open_(c, who=MEENA_T).json()["review"]
    assert b["id"] == a and b["requested_by_you"] is False
    assert sum(1 for x in fake.agent_calls() if x["method"] == "POST") == posts


def posts(fake: FakeAgent) -> int:
    return sum(1 for x in fake.agent_calls() if x["method"] == "POST")


def opened_today(store: MemoryStore, clock: Clock, sub: str = ASHA) -> int:
    from datetime import UTC, datetime

    from agentic_reporting.core.demand_review import COUNT_KIND
    day = datetime.fromtimestamp(clock(), UTC).strftime("%Y-%m-%d")
    got = store.get(f"u:{sub}", COUNT_KIND, day)
    return int(got["opened"]) if got else 0


def test_again_is_accepted_and_defaults_to_false(world) -> None:
    c, fake, *_ = world
    assert service.ReviewOpenRequest(series_id="total", period="2013-06").again is False
    a = open_(c).json()["review"]["id"]
    for again in (False, None):                               # omitted or false: the known review
        kw = {} if again is None else {"again": again}
        assert open_(c, **kw).json()["review"]["id"] == a
    assert posts(fake) == 1
    assert open_(c, again="maybe").status_code == 400
    assert open_(c, again=True).status_code == 202             # accepted: a running review


def test_run_again_on_a_running_review_does_not_call_the_agent(world) -> None:
    c, fake, store, clock, _ = world
    rid = open_(c).json()["review"]["id"]
    clock.t += 2.5                                             # past the 2 s window: a fresh read
    r = open_(c, again=True)
    assert r.status_code == 202 and r.json()["review"]["id"] == rid
    assert r.json()["review"]["state"] == "working"
    assert posts(fake) == 1 and opened_today(store, clock) == 1


def test_run_again_on_a_completed_review_asks_the_agent_and_counts(world) -> None:
    c, fake, store, clock, _ = world
    rid = open_(c).json()["review"]["id"]
    fake.advance(rid, "completed")                             # a "watch": completed by the agent
    clock.t += 2.5
    done = c.get(f"/api/reviews/{rid}").json()["review"]
    assert done["state"] == "completed" and done["sign_off"] is None
    assert (done["can_sign"], done["sign_block"]) == (False, "")
    assert open_(c).json()["review"]["id"] == rid and posts(fake) == 1   # without again: as it is
    assert opened_today(store, clock) == 1
    r = open_(c, again=True)
    assert r.status_code == 202
    new = r.json()["review"]
    assert new["id"] != rid and new["state"] == "submitted" and new["requested_by_you"] is True
    assert posts(fake) == 2 and opened_today(store, clock) == 2
    q = {"series_id": "total", "period": "2013-06"}
    assert c.get("/api/reviews", params=q).json()["review"]["id"] == new["id"]
    assert c.get(f"/api/reviews/{rid}").json()["review"]["state"] == "completed"


def test_run_again_on_a_waiting_review_replaces_it_and_our_record_says_canceled(world) -> None:
    c, fake, store, clock, reviews = world
    rid = open_(c).json()["review"]["id"]
    to_waiting(c, clock, rid)
    clock.t += 2.5
    new = open_(c, again=True).json()["review"]
    assert new["id"] != rid and posts(fake) == 2
    assert fake.tasks[rid]["status"]["state"] == "TASK_STATE_CANCELED"
    assert reviews.links.get(rid)["state"] == "canceled"       # the record, no further read
    listed = {x["id"]: x["state"] for x in c.get("/api/reviews").json()["reviews"]}
    assert listed == {rid: "canceled", new["id"]: "submitted"}
    r = c.post(f"/api/me/reviews/{rid}/decision", headers=as_(RAVI_T), json={"decision": "approve"})
    assert r.status_code == 409 and r.json()["error"] == "finished"


def test_a_run_again_the_agent_refuses_leaves_the_waiting_review_in_place(world) -> None:
    """The agent's full day refuses the new review and leaves the waiting one as it was (its
    store does it in one write: tests/demand_agent/test_demand_store.py). Our side must agree: the page
    still shows the review that waits, and a plain ask (no ``again``) returns it without
    calling the agent, so it cannot replace it."""
    c, fake, _, clock, _ = world
    rid = open_(c).json()["review"]["id"]
    to_waiting(c, clock, rid)
    fake.refuse_now["total"] = "daily_cap"                     # the agent's day is full
    clock.t += 2.5
    refused = open_(c, again=True).json()["review"]
    assert refused["state"] == "rejected" and refused["refusal"]["code"] == "daily_cap"
    assert fake.tasks[rid]["status"]["state"] == "TASK_STATE_INPUT_REQUIRED"
    clock.t += 2.5
    q = {"series_id": "total", "period": "2013-06"}
    shown = c.get("/api/reviews", params=q).json()["review"]
    assert (shown["id"], shown["state"]) == (rid, "input_required")
    del fake.refuse_now["total"]                               # the next day
    before = posts(fake)
    again = open_(c).json()["review"]
    assert again["id"] == rid and posts(fake) == before
    assert fake.tasks[rid]["status"]["state"] == "TASK_STATE_INPUT_REQUIRED"


def test_the_daily_limit_applies_to_a_run_again(world) -> None:
    c, fake, store, clock, _ = world
    rid = open_(c).json()["review"]["id"]
    fake.advance(rid, "completed")
    for m in range(1, 10):                                     # ten today, with the first
        assert open_(c, period=f"2012-{m:02d}").status_code == 202
    clock.t += 2.5
    r = open_(c, again=True)
    assert r.status_code == 429 and r.json()["error"] == "limit"
    assert posts(fake) == 10 and opened_today(store, clock) == 10
    q = {"series_id": "total", "period": "2013-06"}
    assert c.get("/api/reviews", params=q).json()["review"]["id"] == rid   # nothing replaced


def test_a_duplicate_refusal_is_followed_to_the_existing_review(world) -> None:
    c, fake, _, _, _ = world
    from test_demand_review_fake import user_token

    from agentic_reporting.core.demand_review.contract import ReviewRequest
    other = agent_for(fake).send(ReviewRequest(series_id="Bikes", period="2013-10",
                                               trace_id="elsewhere01"), user_token("someone"))
    r = open_(c, series="Bikes", period="2013-10")
    assert r.status_code == 202 and r.json()["review"]["id"] == other["id"]
    q = {"series_id": "Bikes", "period": "2013-10"}
    assert c.get("/api/reviews", params=q).json()["review"]["id"] == other["id"]


def test_refusals_now_and_late(world) -> None:
    c, fake, _, clock, _ = world
    fake.refuse_now["Bikes|Northwest"] = "daily_cap"
    v = open_(c, series="Bikes|Northwest").json()["review"]
    assert v["state"] == "rejected" and v["refusal"]["code"] == "daily_cap"
    fake.refuse_late["Clothing"] = "inside_band"
    v = open_(c, series="Clothing").json()["review"]
    assert v["state"] == "submitted" and v["refusal"] is None
    clock.t += 2.5
    late = c.get(f"/api/reviews/{v['id']}").json()["review"]
    assert late["state"] == "rejected" and late["refusal"] == {
        "code": "inside_band", "message": "Refused by code: inside_band."}
    gets = len(fake.calls)
    clock.t += 60
    c.get(f"/api/reviews/{v['id']}")
    assert len(fake.calls) == gets                           # finished: from the record


def test_one_person_opens_at_most_10_reviews_a_day(world) -> None:
    c, fake, _, clock, _ = world
    for m in range(1, 11):
        assert open_(c, period=f"2012-{m:02d}").status_code == 202
    r = open_(c, period="2012-11")
    assert r.status_code == 429 and r.json()["error"] == "limit"
    assert open_(c, who=RAVI_T, period="2012-11").status_code == 202   # another person
    clock.t += 86400
    assert open_(c, period="2012-12").status_code == 202                # a new day


def test_an_unreachable_agent_on_ask_is_502_and_reads_keep_the_last_view(world) -> None:
    c, fake, _, clock, _ = world
    rid = open_(c).json()["review"]["id"]
    clock.t += 2.5
    fake.connect_failures = 10
    assert c.get(f"/api/reviews/{rid}").json()["review"]["state"] == "submitted"
    r = open_(c, period="2013-07")
    assert r.status_code == 502 and r.json()["error"] == "agent_unavailable"


def test_no_token_secret_note_or_status_text_is_stored_or_printed(world, capsys) -> None:
    c, fake, store, clock, _ = world
    rid = open_(c).json()["review"]["id"]
    to_waiting(c, clock, rid)
    c.post(f"/api/me/reviews/{rid}/decision", headers=as_(RAVI_T), json={"decision": "approve"})
    out = capsys.readouterr().out
    stored = json.dumps([v[0] for v in store._items.values()])
    for secret in (ASHA_T, RAVI_T, SECRET, *fake.issued):
        assert secret not in out and secret not in stored
    note = fake.tasks[rid]["artifacts"][0]["parts"][0]["data"]["note"]
    for words in (note, "Re-testing model 3 of 8"):
        assert words not in out
    assert "Bearer" not in stored
