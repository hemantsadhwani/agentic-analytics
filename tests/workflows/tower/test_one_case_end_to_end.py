"""A case from the replay button to the ticket and the feedback count, through the service's own routes.

Real: the routes and their token check, both desks, the wiring from the environment, the handler, the steps,
the state machine's file, the investigation, the demand agent with its wire format, the action agent, the
rules, the tickets MCP server, the feedback and the Quality page. Stand-ins (``eval/tower_local.py``): AWS
itself, the models (the offline fake one) and Jira (the fake server of the action agent's tests).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("a2a")
pytest.importorskip("fastapi")
pytest.importorskip("jwt")
pytest.importorskip("mcp")

from action_helpers import ACCOUNT, EMAIL, PRODUCT, TOKEN, FakeJira, client_of, running_jira  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from agentic_reporting.agents.action import desk as action_desk  # noqa: E402
from agentic_reporting.agents.action import jira_client  # noqa: E402
from agentic_reporting.agents.action.ticket_items import POLL_KIND  # noqa: E402
from agentic_reporting.agents.improvement.collect import collect  # noqa: E402
from agentic_reporting.api import cloud_api  # noqa: E402
from agentic_reporting.core import agent_cards, feedback, ops, prompts, quality, tracing  # noqa: E402
from agentic_reporting.core import store as state_store  # noqa: E402
from agentic_reporting.core.blobs import LocalBlobs  # noqa: E402
from agentic_reporting.core.feedback_export import export_day  # noqa: E402
from agentic_reporting.core.feedback_record import Feedback  # noqa: E402
from agentic_reporting.workflows.tower import desk as tower_desk  # noqa: E402
from agentic_reporting.workflows.tower import handler, replays  # noqa: E402
from agentic_reporting.workflows.tower.records import VISITOR  # noqa: E402
from demand_agent.devkeys import DevKeys  # noqa: E402
from eval.demand_sample import sample  # noqa: E402
from eval.tower_eval import LIVE_LOOK  # noqa: E402
from eval.tower_local import APPROVER, MachineHere, approver_token, settings, web_service, without_aws  # noqa: E402

SESSION = {"x-visitor-session": "0123456789abcdef"}
RELEASE = "release-abc1234"
Headers = dict[str, str]


class Tower:
    """The service as a browser meets it, and the machine behind it."""

    def __init__(self, machine: MachineHere, keys: DevKeys) -> None:
        self.machine, self.client = machine, TestClient(web_service(keys))
        self.approver = {"authorization": f"Bearer {approver_token(keys)}"}
        self.state = state_store.open_from_env()

    def get(self, path: str, who: Headers) -> Any:
        """The answer of a route that must say yes."""
        reply = self.client.get(path, headers=who)
        assert reply.status_code == 200, reply.text
        return reply.json()

    def post(self, path: str, who: Headers, body: dict[str, Any] | None = None) -> Any:
        """The whole answer, also a refusal. Every run it started has ended."""
        reply = self.client.post(path, headers=who, json=body)
        self.machine.wait()
        return reply

    def replay(self, who: Headers, month: str = "2013-06") -> list[dict[str, Any]]:
        """Press the button; the cases of this run, the biggest first."""
        started = self.post("/api/tower/replay", who, {"month": month})
        assert started.status_code == 202, started.text
        run = started.json()["run_id"]
        return [case for case in self.get("/api/tower/cases", who)["cases"] if case["replay_run"] == run]

    def case(self, case_id: str, who: Headers) -> dict[str, Any]:
        """The case's page."""
        return self.get(f"/api/tower/cases/{case_id}", who)

    def feedback(self) -> list[Feedback]:
        """What was recorded today."""
        return feedback.of_day(self.state, datetime.now(UTC).date())


@pytest.fixture(scope="module")
def keys() -> DevKeys:
    return DevKeys()


@pytest.fixture
def tower(sales: Path, keys: DevKeys, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Tower]:
    """The product in a process that has just started."""
    for held in (state_store._shared, tower_desk._state, action_desk._state, replays._forecasts):
        held.cache_clear()
    monkeypatch.setattr(handler, "_BENCH", None)
    monkeypatch.setattr(cloud_api, "_APP", None)
    quality._VIEW.forget()
    with without_aws(sample(sales), keys, {**settings(tmp_path), "AR_RELEASE": RELEASE}) as machine:
        yield Tower(machine, keys)
    for held in (state_store._shared, tower_desk._state, action_desk._state, replays._forecasts):
        held.cache_clear()
    quality._VIEW.forget()


@pytest.fixture
def jira(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeJira]:
    """Jira is switched on, and its address leads to the fake one."""
    secret = {"site": ACCOUNT.site, "project": ACCOUNT.project, "email": EMAIL, "token": TOKEN}
    monkeypatch.setenv("JIRA_SECRET", json.dumps(secret))
    monkeypatch.setenv("PRODUCT_URL", PRODUCT)
    with running_jira() as fake:
        monkeypatch.setattr(jira_client, "JiraClient", lambda account: client_of(fake))
        yield fake


def edited(case: dict[str, Any]) -> dict[str, Any]:
    """An approver changes one word of the ticket."""
    body = case["action"]["body"].replace("check", "verify")
    assert body != case["action"]["body"]
    return {"decision": "edit", "reason": "wording", "edited_body": body}


def test_a_visitors_replay_carries_the_biggest_case_to_a_person(tower: Tower) -> None:
    cases = tower.replay(SESSION)
    assert (cases[0]["series"], cases[0]["status"], len(cases)) == ("total", "wait_for_person", 5)
    case = tower.case(cases[0]["id"], SESSION)
    units = {fact["name"]: fact["value"] for fact in case["facts"]}
    percent = round(100 * (1 - units["actual_units"] / units["forecast_units"]))
    assert case["title"] == f"All products sold {percent}% under forecast in June 2013"
    assert case["owner"] == VISITOR + SESSION["x-visitor-session"]
    assert case["finding"]["clear_part"]["part"] == "Reseller"
    assert (case["review"]["verdict"], case["review"]["asked_by"]) == ("watch", "system:tower")
    assert (case["action"]["kind"], case["action"]["owner"]) == ("sales_change", "sales-manager/all-regions")
    assert len(case["rules"]) == 6 and all(rule["passed"] for rule in case["rules"])
    rows = tower.get(f"/api/tower/cases/{case['id']}/board", SESSION)["rows"]
    steps = [row["step"] for row in rows if not row["specialist"]]
    assert steps == ["open", "investigate", "review", "propose", "rules", "wait_for_person", "act", "close"]
    assert {row["state"] for row in rows if row["step"] in ("open", "review", "propose", "rules")} == {"done"}


def test_a_case_without_a_clear_part_closes_without_a_ticket(tower: Tower) -> None:
    quiet = [case for case in tower.replay(SESSION) if case["status"] == "close"]
    assert [(case["series"], case["closed_as"]) for case in quiet] == [("Components|France", "no_action")]


def test_a_visitor_decides_nothing(tower: Tower) -> None:
    waiting = tower.replay(SESSION)[0]
    path = f"/api/tower/cases/{waiting['id']}/decision"
    assert tower.post(path, SESSION, {"decision": "approve"}).status_code == 401
    assert tower.post(path, tower.approver, {"decision": "approve"}).status_code == 404      # not theirs
    assert tower.case(waiting["id"], SESSION)["status"] == "wait_for_person"


def test_an_edited_yes_opens_one_ticket_in_jira_and_counts_as_feedback(tower: Tower, jira: FakeJira) -> None:
    waiting = tower.case(tower.replay(tower.approver)[0]["id"], tower.approver)
    path, words = f"/api/tower/cases/{waiting['id']}/decision", edited(waiting)
    assert tower.post(path, tower.approver, words).status_code == 200
    case = tower.case(waiting["id"], tower.approver)
    assert (case["status"], case["closed_as"], case["ticket"]["id"]) == ("close", "ticket_opened", "SCT-1")
    issue = jira.issues["SCT-1"]
    assert issue["summary"] == f"[Replay] {waiting['action']['title']}" and "replay" in issue["labels"]
    assert words["edited_body"] in json.dumps(issue["description"])

    assert tower.post(path, tower.approver, words).json() == case                # the same yes again
    assert list(jira.issues) == ["SCT-1"]
    (row,) = tower.get("/api/tower/audit", tower.approver)["rows"]
    assert (row["decision"], row["reason"], row["id"]) == ("edit", "wording", waiting["id"])

    (signal,) = [found for found in tower.feedback() if found.signal == "edit"]
    assert (signal.agent, signal.reason, signal.by) == ("action", "wording", f"u:{APPROVER}")
    assert signal.prompt.hash == prompts.load("action", "ticket").hash
    assert (signal.release, signal.trace_id) == (RELEASE, waiting["trace_id"])
    counted = tower.get("/api/quality", SESSION)["feedback"]
    assert [week["count"] for week in counted if week["signal"] == "edit"] == [1]


def test_the_improvement_team_finds_the_edit_in_the_nightly_file(tower: Tower, tmp_path: Path) -> None:
    waiting = tower.case(tower.replay(tower.approver)[0]["id"], tower.approver)
    tower.post(f"/api/tower/cases/{waiting['id']}/decision", tower.approver, edited(waiting))
    today, bucket = datetime.now(UTC).date(), LocalBlobs(tmp_path / "artifacts")
    export_day(tower.state, bucket, today)
    failures = collect(bucket, today).failures
    assert [(found.agent, found.signal, found.trace_id) for found in failures] == [
        ("action", "edit", waiting["trace_id"])]


def test_operations_and_the_agents_page_count_the_work_on_a_case(tower: Tower) -> None:
    pytest.importorskip("opentelemetry.sdk.trace")
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    tracing.set_exporter(InMemorySpanExporter())
    ops._cache.clear()
    agent_cards._CARDS.forget()
    tower.replay(tower.approver)
    rows = tower.get("/api/ops", SESSION)["recent"]
    assert {row["route"] for row in rows} == {"case_investigate", "case_propose"}
    stamps = [call for row in rows if row["route"] == "case_propose" for call in row["calls_by_prompt"]]
    assert {(call["agent"], call["prompt"]) for call in stamps} == {("action", "ticket")}
    trace = tower.get(f"/api/ops/trace/{rows[0]['key']}", SESSION)
    assert trace["trace"]["spans"][0]["name"] == "control-tower"
    cards = tower.get("/api/agents", SESSION)["agents"]
    numbers = {card["manifest"]["name"]: card["numbers"] for card in cards}
    assert (numbers["investigation"]["runs"], numbers["action"]["runs"]) == (5, 4)


def test_how_a_jira_ticket_ended_comes_back_as_feedback(tower: Tower, jira: FakeJira) -> None:
    waiting = tower.replay(tower.approver)[0]["id"]
    tower.post(f"/api/tower/cases/{waiting}/decision", tower.approver, {"decision": "approve"})
    jira.close("SCT-1", "cause-confirmed")
    tower.state.delete("org", POLL_KIND, "SCT-1")                                # a minute later
    assert tower.case(waiting, tower.approver)["outcome"] == "cause_confirmed"
    outcomes = [found for found in tower.feedback() if found.signal == "outcome"]
    assert [(found.agent, found.reason) for found in outcomes] == [("investigation", "cause_confirmed")]


def test_a_ticket_of_the_built_in_store_is_closed_on_the_page(tower: Tower) -> None:
    waiting = tower.replay(tower.approver)[0]["id"]
    tower.post(f"/api/tower/cases/{waiting}/decision", tower.approver, {"decision": "approve"})
    ticket = tower.case(waiting, tower.approver)["ticket"]
    assert (ticket["backend"], ticket["status"]) == ("builtin", "open")
    done = tower.post(f"/api/tower/tickets/{ticket['id']}/outcome", tower.approver,
                      {"outcome": "cause_confirmed"}).json()
    assert (done["outcome"], done["ticket"]["status"]) == ("cause_confirmed", "closed")
    assert "outcome" in [found.signal for found in tower.feedback()]


def test_a_second_replay_closes_the_first_only_when_its_own_case_waits(tower: Tower) -> None:
    first = tower.replay(tower.approver)[0]["id"]
    before: list[tuple[str, str]] = []
    real = tower.machine.invoke

    def noted(payload: dict[str, Any]) -> dict[str, Any]:
        before.append((payload["step"], tower.case(first, tower.approver)["status"]))
        return real(payload)
    tower.machine.invoke = noted
    second = tower.replay(tower.approver)[0]
    until_it_waits = before[:[step for step, _ in before].index("wait_for_person") + 1]
    assert {status for _, status in until_it_waits} == {"wait_for_person"}
    assert tower.case(first, tower.approver)["closed_as"] == "not_decided"
    assert second["status"] == "wait_for_person"


def test_a_data_gap_goes_to_the_data_team_without_a_review(tower: Tower) -> None:
    tower.machine.start_execution(stateMachineArn="tower", name="new-sales", input=json.dumps(LIVE_LOOK))
    tower.machine.wait()
    (line,) = tower.get("/api/tower/cases", SESSION)["cases"]
    case = tower.case(line["id"], SESSION)
    assert (case["owner"], case["kind"], case["status"]) == ("org", "data_gap", "wait_for_person")
    assert (case["review"], case["action"]["owner"]) == (None, "data-team")
    rows = tower.get(f"/api/tower/cases/{case['id']}/board", SESSION)["rows"]
    assert "review" not in [row["step"] for row in rows]
