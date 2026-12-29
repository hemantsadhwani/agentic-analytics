"""The control tower's routes, through FastAPI: who may call, what is refused, what comes back.

The desks are stand-ins that note how they were called, so these tests stay true whatever a desk does.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
jwt = pytest.importorskip("jwt")
pytest.importorskip("cryptography")

from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from agentic_reporting.agents.action import desk as action_desk  # noqa: E402
from agentic_reporting.api import service  # noqa: E402
from agentic_reporting.api.routes import tower  # noqa: E402
from agentic_reporting.core import agent_cards, feedback, quality  # noqa: E402
from agentic_reporting.core.quality_views import AgentCards, FeedbackKept, Quality  # noqa: E402
from agentic_reporting.core.refusals import LimitReached, NotFound, NotNow  # noqa: E402
from agentic_reporting.core.tokens import TokenVerifier  # noqa: E402
from agentic_reporting.workflows.tower import desk as tower_desk  # noqa: E402
from agentic_reporting.workflows.tower.records import Case  # noqa: E402
from agentic_reporting.workflows.tower.views import (  # noqa: E402
    Approvals,
    Audit,
    Board,
    CaseList,
    ReplayStarted,
    Summary,
)

FIXTURES = Path(__file__).resolve().parents[2] / "web" / "src" / "fixtures" / "tower"
ISSUER, CLIENT = "https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_TEST", "webclient"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
CASE = "C-0123456789"
SESSION = "0123456789abcdef"
VISITOR = {"x-visitor-session": SESSION}
THUMB = {"signal": "thumb_up", "subject": {"kind": "answer", "id": "a-1"}}

PUBLIC = [("POST", "/api/tower/replay", {}), ("GET", "/api/tower/summary", None),
          ("GET", "/api/tower/cases", None), ("GET", f"/api/tower/cases/{CASE}", None),
          ("GET", f"/api/tower/cases/{CASE}/board", None), ("GET", "/api/agents", None),
          ("GET", "/api/quality", None), ("POST", "/api/feedback", THUMB)]
SIGNED_IN = [("GET", "/api/tower/approvals", None), ("GET", "/api/tower/audit", None)]
APPROVER = [("POST", "/api/tower/warmup", None),
            ("POST", f"/api/tower/cases/{CASE}/decision", {"decision": "approve"}),
            ("POST", f"/api/tower/cases/{CASE}/dismiss", None),
            ("POST", "/api/tower/tickets/T-1/outcome", {"outcome": "cause_confirmed"})]
Call = tuple[str, str, Any]


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def token(name: str, *groups: str, **over: Any) -> dict[str, str]:
    now = int(time.time())
    claims = {"sub": name, "iss": ISSUER, "client_id": CLIENT, "token_use": "access", "iat": now,
              "exp": now + 3600, "username": f"{name}-login", "cognito:groups": list(groups), **over}
    text = jwt.encode(claims, KEY, algorithm="RS256", headers={"kid": "t"})
    return {"authorization": f"Bearer {text}"}


ASHA, RAVI = token("asha", "approver"), token("ravi")


class Desks:
    """Stand-ins for every desk: each call is noted and answered with a page fixture."""

    def __init__(self, patch: pytest.MonkeyPatch) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.refusal: Exception | None = None
        case = Case.model_validate(fixture("cases_by_step")["wait_for_person"])
        started = ReplayStarted.model_validate(fixture("replay"))
        answers: dict[Any, dict[str, Any]] = {
            tower_desk: {"start_replay": started, "warm_up": started,
                         "summary": Summary.model_validate(fixture("summary")),
                         "list_cases": CaseList.model_validate(fixture("cases")), "read_case": case,
                         "board": Board.model_validate(fixture("boards_by_step")["wait_for_person"])},
            action_desk: {"decide": case, "dismiss": case, "close_ticket": case,
                          "approvals": Approvals.model_validate(fixture("approvals")),
                          "audit": Audit.model_validate(fixture("audit"))},
            agent_cards: {"cards": AgentCards.model_validate(fixture("agents"))},
            quality: {"view": Quality.model_validate(fixture("quality"))},
            feedback: {"thumb": FeedbackKept(id="f-1")}}
        for module, functions in answers.items():
            for name, answer in functions.items():
                patch.setattr(module, name, self._stand_in(name, answer))

    def _stand_in(self, name: str, answer: Any) -> Any:
        def call(*given: Any) -> Any:
            self.calls.append((name, given))
            if self.refusal:
                raise self.refusal
            return answer
        return call


@pytest.fixture
def desks(monkeypatch: pytest.MonkeyPatch) -> Desks:
    monkeypatch.delenv("ORIGIN_SECRET", raising=False)
    return Desks(monkeypatch)


@pytest.fixture
def client(desks: Desks) -> TestClient:
    verifier = TokenVerifier(ISSUER, CLIENT, key_for=lambda _t: KEY.public_key())
    return TestClient(service.create_app(get_app=lambda: None, get_web=lambda: None, verifier=verifier))


def ask(client: TestClient, call: Call, headers: dict[str, str] | None = None) -> Any:
    method, path, body = call
    return client.request(method, path, json=body, headers=headers)


# --- who may call -----------------------------------------------------------------------------------

def test_the_lists_above_name_every_route() -> None:
    patterns = {(method, route.path) for route in tower.router.routes for method in route.methods}
    assert len(patterns) == len(PUBLIC) + len(SIGNED_IN) + len(APPROVER) == 14


@pytest.mark.parametrize("call", PUBLIC)
def test_a_visitor_and_a_signed_in_person_may_call(client: TestClient, call: Call) -> None:
    assert ask(client, call, VISITOR).is_success
    assert ask(client, call, RAVI).is_success


@pytest.mark.parametrize("call", SIGNED_IN)
def test_the_lists_of_decisions_need_a_sign_in(client: TestClient, call: Call) -> None:
    refused = ask(client, call, VISITOR)
    assert (refused.status_code, refused.json()["error"]) == (401, "not_signed_in")
    assert ask(client, call, RAVI).is_success


@pytest.mark.parametrize("call", APPROVER)
def test_only_an_approver_decides(client: TestClient, desks: Desks, call: Call) -> None:
    assert ask(client, call, VISITOR).status_code == 401
    refused = ask(client, call, RAVI)
    assert (refused.status_code, refused.json()["error"]) == (403, "forbidden")
    assert desks.calls == []
    assert ask(client, call, ASHA).is_success


@pytest.mark.parametrize("call", PUBLIC[:5] + PUBLIC[-1:] + SIGNED_IN + APPROVER)
def test_a_bad_token_is_refused_and_never_read_as_a_visitor(client: TestClient, call: Call) -> None:
    for headers in ({"authorization": "Bearer nonsense"}, token("asha", "approver", token_use="id")):
        assert ask(client, call, {**headers, **VISITOR}).status_code == 401


def test_the_caller_comes_from_the_token_else_from_the_session(client: TestClient, desks: Desks) -> None:
    for headers in ({**ASHA, **VISITOR}, VISITOR, {}, {"x-visitor-session": "too short"}):
        ask(client, PUBLIC[1], headers)
    callers = [given[0] for _, given in desks.calls]
    assert [(caller.owner, caller.approver) for caller in callers] == [
        ("u:asha", True), (f"u:visitor-{SESSION}", False), ("", False), ("", False)]


def test_a_visitor_without_a_session_cannot_own_a_replay(client: TestClient, desks: Desks) -> None:
    refused = client.post("/api/tower/replay", json={})
    assert refused.status_code == 400 and "x-visitor-session" in refused.json()["message"]
    assert desks.calls == []


def test_a_thumb_is_passed_on_with_its_caller(client: TestClient, desks: Desks) -> None:
    ask(client, PUBLIC[-1], VISITOR)
    ask(client, PUBLIC[-1], RAVI)
    assert [given[2] for _, given in desks.calls] == [f"u:visitor-{SESSION}", "u:ravi"]


# --- what is refused before a desk is asked -----------------------------------------------------------

@pytest.mark.parametrize(("path", "body"), [
    ("/api/tower/replay", {"month": "2013-05"}),
    ("/api/tower/replay", {"month": "2013-06", "owner": "u:asha"}),
    (f"/api/tower/cases/{CASE}/decision", {"decision": "maybe"}),
    (f"/api/tower/cases/{CASE}/decision", {"decision": "edit", "edited_title": "New"}),
    (f"/api/tower/cases/{CASE}/decision", {"decision": "edit", "reason": "wording"}),
    (f"/api/tower/cases/{CASE}/decision", {"decision": "approve", "edited_title": "New"}),
    (f"/api/tower/cases/{CASE}/decision", {"decision": "edit", "reason": "wording",
                                           "edited_body": "One. Two. Three. Four."}),
    ("/api/tower/cases/not-a-case/dismiss", {}),
    ("/api/tower/tickets/T-1/outcome", {"outcome": "fixed"}),
    ("/api/feedback", {"signal": "approve", "subject": {"kind": "case", "id": CASE}}),
    ("/api/feedback", {"signal": "thumb_up", "subject": {"kind": "case", "id": "words are not an id"}}),
    ("/api/feedback", {**THUMB, "comment": "free text"})])
def test_a_wrong_shape_is_400_in_the_one_error_shape(client: TestClient, desks: Desks, path: str,
                                                    body: dict[str, Any]) -> None:
    refused = client.post(path, json=body, headers=ASHA)
    assert (refused.status_code, refused.json()["error"]) == (400, "bad_request")
    assert refused.json()["message"] and desks.calls == []


def test_an_unknown_status_is_400(client: TestClient) -> None:
    assert client.get("/api/tower/cases?status=sleeping").status_code == 400


# --- what comes back --------------------------------------------------------------------------------

def test_a_desk_gets_what_was_asked(client: TestClient, desks: Desks) -> None:
    client.post("/api/tower/replay", json={"month": "2013-07"}, headers=VISITOR)
    client.get("/api/tower/cases?status=rules")
    client.post(f"/api/tower/cases/{CASE}/decision", headers=ASHA,
                json={"decision": "edit", "reason": "wording", "edited_title": "Better words"})
    (_, replay), (_, listed), (_, decided) = desks.calls
    assert (replay[1], listed[1], decided[1]) == ("2013-07", "rules", CASE)
    decision = decided[2]
    assert (decision.by, decision.reason, decision.edited_title) == ("u:asha", "wording", "Better words")


@pytest.mark.parametrize(("refusal", "status", "body"), [
    (NotFound("C-1"), 404, {"error": "not_found", "message": "No such thing here."}),
    (NotNow("This case is already decided."), 409,
     {"error": "not_now", "message": "This case is already decided."}),
    (LimitReached("Today's replays are used up."), 429,
     {"error": "limit", "message": "Today's replays are used up."})])
def test_a_desks_no_becomes_http(client: TestClient, desks: Desks, refusal: Exception, status: int,
                                 body: dict[str, str]) -> None:
    desks.refusal = refusal
    answer = client.post("/api/tower/replay", json={}, headers=VISITOR)
    assert (answer.status_code, answer.json()) == (status, body)


def test_the_contract_names_every_route_and_its_model(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    for route in tower.router.routes:
        method = next(iter(route.methods)).lower()
        answers = paths[route.path][method]["responses"]
        good = next(answers[code] for code in ("200", "201", "202") if "$ref" in str(answers.get(code)))
        assert good["content"]["application/json"]["schema"]["$ref"]
