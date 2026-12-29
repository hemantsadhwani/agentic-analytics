"""The two agents joined, in one process, with nothing faked between them (ADR-0036).

    browser call -> the sales assistant's FastAPI routes (api/routes/)
                 -> demand_review.Reviews -> demand_review.client.DemandAgent (plain HTTP+JSON)
                 -> the demand agent's Lambda entry (lambda_front.handle, a function URL event)
                 -> its real ASGI app: door -> A2A SDK -> executor -> task store
                 -> the real worker (the pipeline's backtest frame, the offline note writer)

Every other demand test checks one side against a stand-in for the other. This file is the
proof that the two sides agree on the wire: the paths, the headers, the task JSON, where the
verdict, the refusal and the sign-off sit, and which HTTP status means what. The only stand-ins
are the ones the cloud replaces too: tokens are signed with a local key (same claims, same
verifier), the task table is SQLite (same rules as DynamoDB, tests/demand_agent/test_demand_store.py),
"start the worker Lambda" is a list the test drains by calling the worker itself, and the
network is one small httpx transport that turns each request into the event a function URL
would deliver.

Needs samples/adventureworks.sqlite (the forecasting tests' data); skipped without it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("a2a")
pytest.importorskip("jwt")
pytest.importorskip("pandas")

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from agentic_reporting.api import service  # noqa: E402
from agentic_reporting.core.demand_review import Reviews  # noqa: E402
from agentic_reporting.core.demand_review.client import DemandAgent  # noqa: E402
from agentic_reporting.core.store.memory import MemoryStore  # noqa: E402
from agentic_reporting.core.tokens import TokenVerifier  # noqa: E402
from demand_agent.app import Deps  # noqa: E402
from demand_agent.devkeys import DevKeys  # noqa: E402
from demand_agent.door import Signin  # noqa: E402
from demand_agent.note import NoteFake  # noqa: E402
from demand_agent.taskstore import STALE_SECONDS, STALLED, ReviewStore, SqliteTable  # noqa: E402
from demand_agent.worker import DONE, READY, WorkerDeps, review  # noqa: E402
from eval.demand_sample import sample  # noqa: E402
from eval.demand_wire import AGENT_URL, Clock, FunctionUrl  # noqa: E402

DB = Path(__file__).resolve().parents[2] / "samples" / "adventureworks.sqlite"
pytestmark = pytest.mark.skipif(not DB.is_file(), reason="needs samples/adventureworks.sqlite")

AGENT_CLIENT, WEB_CLIENT, RESOURCE = "sales-assistant", "web", "aref-test-demand"
ASHA, RAVI, MEENA = "asha-sub", "ravi-sub", "meena-sub"
# total, June 2013: outside the band on the sample store, and a "watch" by the frozen rules:
# the agent completes it itself. Components, June 2013: a "re_evaluate", which waits for a planner.
OUTSIDE = ("total", "2013-06")
SIGNED = ("Components", "2013-06")


class Minted:
    """The sales assistant's token source: one scope per token, signed with the local key."""

    def __init__(self, keys: DevKeys) -> None:
        self.keys, self.asked = keys, []

    def token(self, scope: str) -> str:
        self.asked.append(scope)
        return self.keys.agent_token(AGENT_CLIENT, [f"{RESOURCE}/{scope}"])

    def drop(self, scope: str) -> None:
        pass


class NoCore:
    def health(self) -> tuple[int, dict[str, Any]]:
        return 200, {"ok": True, "enabled": True}

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"a review route touched the chat core ({name})")


class World:
    def __init__(self) -> None:
        self.keys = DevKeys()
        self.clock = Clock()                                   # one clock for both sides
        self.tasks = ReviewStore(SqliteTable(":memory:"), clock=self.clock)
        self.queue: list[tuple[str, str]] = []                 # what the front door handed off
        s = sample(DB)
        self.worker = WorkerDeps(store=self.tasks, forecast_store=lambda: s.store,
                                 warehouse=lambda: DB, provider=NoteFake, retest=s.retest)
        signin = Signin(TokenVerifier(self.keys.issuer, AGENT_CLIENT, key_for=self.keys.key_for),
                        TokenVerifier(self.keys.issuer, WEB_CLIENT, key_for=self.keys.key_for),
                        RESOURCE)
        self.network = FunctionUrl(Deps(
            store=self.tasks, dispatch=lambda task_id, trace: self.queue.append((task_id, trace)),
            signin=signin, token_url=f"{AGENT_URL}/token", resource=RESOURCE))
        self.wire = httpx.Client(transport=self.network, base_url=AGENT_URL)
        self.minted = Minted(self.keys)
        self.records = MemoryStore(clock=self.clock)
        self.reviews = self.sales_side(self.records)
        self.site = self.site_for(self.reviews)

    def sales_side(self, records: Any) -> Reviews:
        return Reviews(DemandAgent(AGENT_URL, self.minted, self.wire, clock=self.clock), records,
                       self.clock)

    def site_for(self, reviews: Reviews) -> TestClient:
        verifier = TokenVerifier(self.keys.issuer, WEB_CLIENT, key_for=self.keys.key_for)
        return TestClient(service.create_app(get_app=NoCore, get_web=lambda: None,
                                             verifier=verifier, get_reviews=lambda: reviews))

    def person(self, sub: str, *groups: str) -> dict[str, str]:
        return {"authorization": f"Bearer {self.keys.user_token(WEB_CLIENT, sub, list(groups))}"}

    def run_worker(self) -> list[str]:
        """The worker Lambda, for everything the front door handed off."""
        done = [review(task_id, trace, self.worker) for task_id, trace in self.queue]
        self.queue.clear()
        return done

    def later(self, seconds: float = 3.0) -> None:
        self.clock.t += seconds                # past the sales side's 2 s "still fresh" window


@pytest.fixture
def w() -> World:
    return World()


def ask(w: World, who: dict[str, str], series: str = OUTSIDE[0], period: str = OUTSIDE[1],
        site: TestClient | None = None, again: bool | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"series_id": series, "period": period}
    if again is not None:
        body["again"] = again
    r = (site or w.site).post("/api/me/reviews", headers=who, json=body)
    assert r.status_code == 202, r.text
    return r.json()["review"]


def read(w: World, rid: str, who: dict[str, str] | None = None) -> dict[str, Any]:
    w.later()
    r = w.site.get(f"/api/me/reviews/{rid}", headers=who) if who else w.site.get(f"/api/reviews/{rid}")
    assert r.status_code == 200, r.text
    return r.json()["review"]


def decide(w: World, rid: str, who: dict[str, str], decision: str = "approve", comment: str = ""):
    return w.site.post(f"/api/me/reviews/{rid}/decision", headers=who,
                       json={"decision": decision, "comment": comment})


# --- the whole life of one review ---------------------------------------------------------------

def test_a_review_from_the_question_to_the_signature(w: World, capsys) -> None:
    asha, ravi, meena = (w.person(ASHA, "demand-planner"), w.person(RAVI, "demand-planner"),
                         w.person(MEENA, "approver"))

    # Before anyone asks: the feature is there (the card passed its pin), no review yet.
    first = w.site.get("/api/reviews", params={"series_id": SIGNED[0], "period": SIGNED[1]}).json()
    assert first == {"available": True, "review": None}

    # Asha asks. The answer comes at once: stored, handed to the worker, nothing computed yet.
    opened = ask(w, asha, *SIGNED)
    rid = opened["id"]
    assert opened["state"] == "submitted" and opened["requested_by_you"] is True
    assert opened["agent"]["protocol"] == "A2A 1.0" and opened["agent"]["binding"] == "HTTP+JSON"
    assert w.queue == [(rid, opened["trace_id"])]             # one hand-off, the caller's trace id

    # The worker runs: its own data, every number by code. The verdict asks for a model review,
    # so the review waits for a planner.
    assert w.run_worker() == ["TASK_STATE_INPUT_REQUIRED"]
    waiting = read(w, rid)
    assert waiting["state"] == "input_required" and waiting["not_understood"] is False
    assert waiting["status_text"] == READY
    v = waiting["verdict"]
    assert (v["series_id"], v["period"], v["verdict"]) == (*SIGNED, "re_evaluate")
    assert v["record"]["inside_band"] is False and v["sign_off"] is None
    assert len(v["models"]) == 8 and v["note_source"] == "model"
    assert waiting["can_sign"] is False                        # nobody is signed in on this read

    # Who may sign is the agent's rule. The page's hints agree with it, and the agent enforces it.
    assert read(w, rid, asha)["sign_block"] != "" and read(w, rid, ravi)["can_sign"] is True
    for who, code in ((asha, "four_eyes"), (meena, "not_a_planner")):
        refused = decide(w, rid, who)
        assert refused.status_code == 403 and refused.json()["error"] == code, refused.text
    assert read(w, rid)["state"] == "input_required"           # a refused decision changed nothing

    # Ravi signs: one write on the agent's side, signed and completed together.
    signed = decide(w, rid, ravi, "approve", "Seen. Raise it in the January review.")
    assert signed.status_code == 200, signed.text
    done = signed.json()["review"]
    assert done["state"] == "completed"
    assert done["sign_off"] == {"decision": "approve", "at": done["sign_off"]["at"], "by_you": True,
                                "comment": "Seen. Raise it in the January review."}
    assert read(w, rid, asha)["sign_off"]["by_you"] is False

    # A finished review takes no second decision.
    again = decide(w, rid, ravi, "decline")
    assert again.status_code == 409, again.text

    # On the agent's side: the task is COMPLETED, the verdict names who signed, and the worker's
    # numbers are untouched by the signature.
    task = json.loads(w.tasks.table.read(rid).body)
    assert task["status"]["state"] == "TASK_STATE_COMPLETED"
    stored = task["artifacts"][0]["parts"][0]["data"]
    assert stored["signOff"]["by"] == RAVI and stored["requestedBy"] == ASHA
    # What the page was shown is what the agent stored: same figures, the two user ids dropped.
    from agentic_reporting.core.demand_review.contract import from_wire
    plain = from_wire(stored)
    assert {k: x for k, x in plain.items() if k not in ("sign_off", "requested_by")} == {
        k: x for k, x in v.items() if k != "sign_off"}
    assert [m["role"] for m in task["history"]] == ["ROLE_USER", "ROLE_USER"]

    # One trace id joins both agents' log lines, and no token is in any line or in the task.
    out = capsys.readouterr().out
    lines = [json.loads(x) for x in out.splitlines() if x.startswith("{")]
    trace = opened["trace_id"]
    joined = {x["event"] for x in lines if x.get("trace_id") == trace}
    assert {"demand_review_opened", "demand_review_decided",                    # the sales assistant
            "demand_opened", "demand_dispatched", "demand_signed",              # the front door
            "demand_worker_started", "demand_worker_ready"} <= joined           # the worker
    assert all(x.get("task_id") == rid for x in lines if x.get("trace_id") == trace)
    for secret in (asha["authorization"][7:], ravi["authorization"][7:]):
        assert secret not in out and secret not in json.dumps(task)
    assert "eyJ" not in json.dumps(task)                       # no JWT of any kind in the task

    # The sales assistant asked for the narrowest scope each call needs.
    assert set(w.minted.asked) == {"review.request", "review.read", "review.sign"}


def test_a_review_from_the_question_to_a_verdict_the_agent_completed_itself(w: World) -> None:
    asha, ravi = w.person(ASHA, "demand-planner"), w.person(RAVI, "demand-planner")
    opened = ask(w, asha)
    rid = opened["id"]
    # "watch" asks nobody to do anything: the worker ends the review COMPLETED, unsigned.
    assert w.run_worker() == ["TASK_STATE_COMPLETED"]
    for who in (None, asha, ravi):
        page = read(w, rid, who)
        assert page["state"] == "completed" and page["status_text"] == DONE
        assert page["sign_off"] is None and page["verdict"]["sign_off"] is None
        assert page["verdict"]["verdict"] == "watch"
        assert (page["can_sign"], page["sign_block"]) == (False, "")
    late = decide(w, rid, ravi)                                # nothing to sign: it is finished
    assert late.status_code == 409 and late.json()["error"] == "finished", late.text
    task = json.loads(w.tasks.table.read(rid).body)
    assert task["status"]["state"] == "TASK_STATE_COMPLETED"
    assert task["artifacts"][0]["parts"][0]["data"].get("signOff") is None   # empty, as stored
    assert [m["role"] for m in task["history"]] == ["ROLE_USER"]  # no decision was written


def _agent_tasks(w: World) -> list[str]:
    """Every task the demand agent stored, newest first."""
    return [e.task_id for e in w.tasks.table.index(w.clock())]


def _pointed(w: World, series: str, period: str) -> str:
    w.later()
    return w.site.get("/api/reviews", params={"series_id": series, "period": period}).json()[
        "review"]["id"]


def test_run_again_after_a_completed_review_opens_a_new_one(w: World) -> None:
    asha = w.person(ASHA)
    first = ask(w, asha)
    assert w.run_worker() == ["TASK_STATE_COMPLETED"]
    # Without "again" the known review comes back, and the agent is not asked a second time.
    assert ask(w, asha)["id"] == first["id"] and ask(w, asha, again=False)["id"] == first["id"]
    assert _agent_tasks(w) == [first["id"]] and w.queue == []
    w.later()
    second = ask(w, asha, again=True)
    assert second["id"] != first["id"] and second["state"] == "submitted"
    assert _agent_tasks(w) == [second["id"], first["id"]]
    assert _pointed(w, *OUTSIDE) == second["id"]               # the series-month: the new review
    assert read(w, first["id"])["state"] == "completed"          # the old one stands as it was
    assert w.run_worker() == ["TASK_STATE_COMPLETED"]
    assert read(w, second["id"])["state"] == "completed"


def test_run_again_replaces_a_review_that_waits_for_a_planner(w: World) -> None:
    asha, ravi = w.person(ASHA), w.person(RAVI, "demand-planner")
    first = ask(w, asha, *SIGNED)
    assert w.run_worker() == ["TASK_STATE_INPUT_REQUIRED"]
    assert ask(w, asha, *SIGNED)["id"] == first["id"]            # without "again": the same one
    assert _agent_tasks(w) == [first["id"]] and w.queue == []
    w.later()
    second = ask(w, asha, *SIGNED, again=True)
    assert second["id"] != first["id"] and second["state"] == "submitted"
    assert _agent_tasks(w) == [second["id"], first["id"]]
    # Our record of the old review says canceled at once (the list reads records only).
    assert w.reviews.links.get(first["id"])["state"] == "canceled"
    listed = {x["id"]: x["state"] for x in w.site.get("/api/reviews").json()["reviews"]}
    assert listed == {first["id"]: "canceled", second["id"]: "submitted"}
    assert _pointed(w, *SIGNED) == second["id"]
    old = json.loads(w.tasks.table.read(first["id"]).body)
    assert old["status"]["state"] == "TASK_STATE_CANCELED"
    assert old["metadata"]["replacedBy"] == second["id"]
    # The planner can no longer sign the old one; the new one waits for him after its run.
    assert decide(w, first["id"], ravi).status_code == 409
    assert w.run_worker() == ["TASK_STATE_INPUT_REQUIRED"]
    signed = decide(w, second["id"], ravi)
    assert signed.status_code == 200 and signed.json()["review"]["state"] == "completed"


# --- refusals decided by the agent's own data arrive later, as REJECTED --------------------------

def test_a_month_inside_the_band_is_refused_by_the_worker_and_may_be_asked_again(w: World) -> None:
    asha = w.person(ASHA)
    inside = next(p for p in ("2013-07", "2013-08", "2013-09")
                  if _inside(sample(DB).store, "Bikes", p))
    opened = ask(w, asha, "Bikes", inside)
    assert opened["state"] == "submitted"                       # the door did no data work
    assert w.run_worker() == ["TASK_STATE_REJECTED"]
    refused = read(w, opened["id"])
    assert refused["state"] == "rejected" and refused["refusal"]["code"] == "inside_band"
    assert refused["verdict"] is None
    # A refused review does not hold the series and month: asking again opens a new task.
    second = ask(w, asha, "Bikes", inside)
    assert second["id"] != opened["id"] and second["state"] == "submitted"


def test_an_unknown_series_is_refused_by_the_worker(w: World) -> None:
    opened = ask(w, w.person(ASHA), "Bikes|Atlantis", "2013-06")
    assert w.run_worker() == ["TASK_STATE_REJECTED"]
    assert read(w, opened["id"])["refusal"]["code"] == "unknown_series"


def _inside(store: Path, series: str, period: str) -> bool:
    import sqlite3
    with sqlite3.connect(store) as c:
        row = c.execute("SELECT p10, p90, actual FROM forecast_history WHERE series_id = ? AND "
                        "period = ? AND step = 1", (series, period)).fetchone()
    return row is not None and row[0] <= row[2] <= row[1]


# --- one live review per series and month, whoever asks -------------------------------------------

def test_a_second_caller_is_pointed_to_the_review_that_is_already_open(w: World) -> None:
    first = ask(w, w.person(ASHA))
    # Another process of the sales assistant, with no record of that review, asks the agent.
    other_site = w.site_for(w.sales_side(MemoryStore(clock=w.clock)))
    second = ask(w, w.person(RAVI, "demand-planner"), site=other_site)
    assert second["id"] == first["id"]                          # the agent's duplicate pointer
    assert second["requested_by_you"] is False                  # Ravi did not ask for it
    assert len(w.queue) == 1                                    # and no second worker was started


# --- a review nobody is working on does not stay "working" ----------------------------------------

def test_a_review_whose_worker_never_ran_fails_on_the_next_read_and_frees_the_month(w: World) -> None:
    asha = w.person(ASHA)
    opened = ask(w, asha)
    w.queue.clear()                                             # the worker never starts
    assert read(w, opened["id"])["state"] == "submitted"
    w.later(STALE_SECONDS + 5)
    stalled = read(w, opened["id"])
    assert stalled["state"] == "failed" and stalled["status_text"] == STALLED
    again = ask(w, asha)                                        # the month can be asked again
    assert again["id"] != opened["id"] and again["state"] == "submitted"
    # The late worker of the first task finds it finished and writes nothing.
    assert review(opened["id"], opened["trace_id"], w.worker) == "stopped"


# --- the feature's public face ---------------------------------------------------------------------

def test_the_card_the_client_pins_is_the_card_the_agent_serves(w: World) -> None:
    card = w.wire.get("/.well-known/agent-card.json").json()
    assert w.reviews.available() is True
    assert w.reviews.agent.interface == AGENT_URL and w.reviews.agent.name == card["name"][:80]
    health = w.site.get("/api/health").json()["demand"]
    assert health == {"enabled": True, "agent": "agent.test", "card_ok": True}
