"""The A2A client (agentic_reporting/core/demand_review/client.py) against the fake agent, offline.

Proved here: the card pin (wrong host, missing skill, missing interface, another version: the
feature is unavailable and nothing else is called); the client-token cache (one request per
scope until 60 s before expiry, the narrowest scope per call, HTTP Basic, a 401 drops the
token); ``A2A-Version: 1.0`` on every agent call; the user token on open and decide only, never
on reads; one retry after a connection error for reads, none for sends; no redirect followed;
no token or secret in any exception or printed line.
"""

from __future__ import annotations

import httpx
import pytest
from test_demand_review_fake import (
    AGENT,
    PLANNER,
    RESOURCE,
    REST,
    SECRET,
    TOKEN_URL,
    FakeAgent,
    agent_for,
    card,
    user_token,
)

from agentic_reporting.core.demand_review.client import AppClient, ClientCredentials, DemandAgent
from agentic_reporting.core.demand_review.contract import PlannerDecision, ReviewRequest, to_wire
from agentic_reporting.core.demand_review.errors import AgentNotFound, AgentRefused, AgentUnavailable


class Clock:
    def __init__(self, t: float = 1_800_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def req(series: str = "total", period: str = "2013-06") -> ReviewRequest:
    return ReviewRequest(series_id=series, period=period, trace_id="trace1234abcd")


# --- the card pin -----------------------------------------------------------------------------

@pytest.mark.parametrize("body", [
    card(url="https://elsewhere.example/a2a/rest"),            # interface on another host
    card(url="http://agent.example/a2a/rest"),                  # another scheme
    card(url="https://agent.example:8443/a2a/rest"),            # another port
    card(skill="something-else"),                               # not our skill
    card(binding="GRPC"),                                       # no HTTP+JSON interface
    card(version="0.3"),                                        # not A2A 1.0
    {"name": "x"},                                              # not a card
])
def test_a_card_that_fails_the_pin_makes_the_feature_unavailable_and_calls_nothing_else(body) -> None:
    fake = FakeAgent(card_body=body)
    agent = agent_for(fake)
    with pytest.raises(AgentUnavailable):
        agent.card()
    with pytest.raises(AgentUnavailable):
        agent.send(req(), user_token("asha"))
    with pytest.raises(AgentUnavailable):
        agent.get("abc")
    assert [c["url"] for c in fake.calls] == [f"{AGENT}/.well-known/agent-card.json"]
    assert agent.card_ok is False


def test_a_card_error_is_unavailable_and_rechecked_after_a_minute() -> None:
    clock = Clock()
    fake = FakeAgent(card_status=500)
    agent = agent_for(fake, clock)
    with pytest.raises(AgentUnavailable):
        agent.card()
    clock.t += 30
    with pytest.raises(AgentUnavailable):
        agent.card()
    assert len(fake.calls) == 1                     # not hammered
    fake.card_status = 200
    clock.t += 31
    assert agent.card() == REST and agent.card_ok is True
    assert len(fake.calls) == 2


def test_a_good_card_is_read_once() -> None:
    fake = FakeAgent()
    agent = agent_for(fake)
    assert agent.card() == REST and agent.name == "demand-planning-agent"
    agent.card()
    assert len(fake.calls) == 1


def test_the_card_url_and_paths_are_built_from_the_pinned_address_only() -> None:
    fake = FakeAgent()
    agent = agent_for(fake)
    t = agent.send(req(), user_token("asha"))
    t["status"]["message"] = {"parts": [{"text": "see https://evil.example/x"}]}
    agent.get(t["id"])
    hosts = {httpx.URL(c["url"]).host for c in fake.calls}
    assert hosts == {"agent.example", "auth.example"}
    with pytest.raises(AgentNotFound):
        agent.get("../../evil")                     # not a task id: never put in a path


def test_a_redirect_is_never_followed() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://evil.example/card"})
    http = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    agent = DemandAgent(AGENT, ClientCredentials(AppClient(TOKEN_URL, "c", "s", "r"), http), http)
    with pytest.raises(AgentUnavailable):
        agent.card()
    assert calls == [f"{AGENT}/.well-known/agent-card.json"]


# --- tokens -------------------------------------------------------------------------------------

def test_one_token_request_per_scope_until_near_expiry_and_the_narrowest_scope_per_call() -> None:
    clock = Clock()
    fake = FakeAgent()
    agent = agent_for(fake, clock)
    t = agent.send(req(), user_token("asha"))
    for _ in range(3):
        agent.get(t["id"])
    agent.decide(t["id"], PlannerDecision(decision="approve"), user_token("ravi", [PLANNER]))
    assert fake.tokens_issued == {f"{RESOURCE}/review.request": 1, f"{RESOURCE}/review.read": 1,
                                  f"{RESOURCE}/review.sign": 1}
    by_call = [(c["method"], c["url"].rsplit("/", 1)[-1], fake.issued.get(
        c["headers"].get("authorization", "").removeprefix("Bearer "))) for c in fake.agent_calls()]
    assert by_call[1:] == [("POST", "message:send", f"{RESOURCE}/review.request"),
                           ("GET", t["id"], f"{RESOURCE}/review.read"),
                           ("GET", t["id"], f"{RESOURCE}/review.read"),
                           ("GET", t["id"], f"{RESOURCE}/review.read"),
                           ("POST", "message:send", f"{RESOURCE}/review.sign")]
    clock.t += 3600 - 61                            # still valid: cached
    agent.get(t["id"])
    assert fake.tokens_issued[f"{RESOURCE}/review.read"] == 1
    clock.t += 2                                    # inside the last 60 s: a fresh one
    agent.get(t["id"])
    assert fake.tokens_issued[f"{RESOURCE}/review.read"] == 2


def test_the_token_request_is_basic_auth_with_one_scope() -> None:
    fake = FakeAgent()
    agent = agent_for(fake)
    agent.send(req(), user_token("asha"))
    tok = [c for c in fake.calls if c["url"] == TOKEN_URL]
    assert len(tok) == 1
    assert tok[0]["headers"]["authorization"].startswith("Basic ")
    assert tok[0]["body"] == {"grant_type": ["client_credentials"], "scope": [f"{RESOURCE}/review.request"]}


def test_a_401_drops_that_scope_token() -> None:
    fake = FakeAgent()
    agent = agent_for(fake)
    t = agent.send(req(), user_token("asha"))
    agent.get(t["id"])
    fake.revoked |= set(fake.issued)
    with pytest.raises(AgentRefused) as e:
        agent.get(t["id"])
    assert (e.value.status, e.value.code) == (401, "not_signed_in")
    agent.get(t["id"])                              # a fresh token was asked for
    assert fake.tokens_issued[f"{RESOURCE}/review.read"] == 2


# --- headers ------------------------------------------------------------------------------------

def test_every_agent_call_sends_a2a_version_and_the_user_token_only_where_required() -> None:
    fake = FakeAgent()
    agent = agent_for(fake)
    asha, ravi = user_token("asha"), user_token("ravi", [PLANNER])
    t = agent.send(req(), asha)
    agent.get(t["id"])
    agent.get(t["id"])
    agent.decide(t["id"], PlannerDecision(decision="decline", comment="Too early."), ravi)
    calls = fake.agent_calls()
    assert all(c["headers"].get("a2a-version") == "1.0" for c in calls)
    users = [(c["method"], c["headers"].get("x-user-authorization")) for c in calls]
    assert users == [("GET", None), ("POST", f"Bearer {asha}"), ("GET", None), ("GET", None),
                     ("POST", f"Bearer {ravi}")]
    sent = calls[1]["body"]
    assert sent["configuration"] == {"returnImmediately": True}
    assert sent["message"]["role"] == "ROLE_USER" and "taskId" not in sent["message"]
    assert sent["message"]["parts"] == [{"data": to_wire(req().model_dump()),
                                         "mediaType": "application/json"}]
    decided = calls[-1]["body"]["message"]
    assert decided["taskId"] == t["id"]
    assert decided["parts"][0]["data"] == {"kind": "planner_decision", "version": 1,
                                           "decision": "decline", "comment": "Too early."}
    assert calls[1]["body"]["message"]["messageId"] != decided["messageId"]


def test_403_codes_come_through() -> None:
    fake = FakeAgent()
    agent = agent_for(fake)
    asha = user_token("asha", [PLANNER])
    t = agent.send(req(), asha)
    agent.get(t["id"])
    agent.get(t["id"])
    for who, code in ((user_token("ravi"), "not_a_planner"), (asha, "four_eyes")):
        with pytest.raises(AgentRefused) as e:
            agent.decide(t["id"], PlannerDecision(decision="approve"), who)
        assert (e.value.status, e.value.code) == (403, code)


# --- retries ------------------------------------------------------------------------------------

def test_a_read_is_retried_once_after_a_connection_error() -> None:
    fake = FakeAgent()
    agent = agent_for(fake)
    t = agent.send(req(), user_token("asha"))
    agent.tokens.token("review.read")              # cached: the failures hit the agent call
    fake.connect_failures = 1
    assert agent.get(t["id"])["status"]["state"] == "TASK_STATE_WORKING"
    fake.connect_failures = 2
    with pytest.raises(AgentUnavailable):
        agent.get(t["id"])


def test_a_send_is_never_retried() -> None:
    fake = FakeAgent()
    agent = agent_for(fake)
    agent.card()
    agent.tokens.token("review.request")
    before = len(fake.calls)
    fake.connect_failures = 1
    with pytest.raises(AgentUnavailable):
        agent.send(req(), user_token("asha"))
    assert len(fake.calls) == before + 1 and fake.tasks == {}


def test_an_oversized_or_non_json_reply_is_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("agent-card.json"):
            return httpx.Response(200, content=b"x" * 1_000_001)
        return httpx.Response(200, content=b"not json")
    http = httpx.Client(transport=httpx.MockTransport(handler))
    agent = DemandAgent(AGENT, ClientCredentials(AppClient(TOKEN_URL, "c", "s", "r"), http), http)
    with pytest.raises(AgentUnavailable, match="too large"):
        agent.card()


def test_no_token_or_secret_in_errors_or_printed_lines(capsys) -> None:
    fake = FakeAgent()
    agent = agent_for(fake)
    asha = user_token("asha")
    t = agent.send(req(), asha)
    fake.revoked |= set(fake.issued)
    errors = []
    for fn in (lambda: agent.get(t["id"]),
               lambda: agent.decide(t["id"], PlannerDecision(decision="approve"), asha)):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            errors.append(repr(e) + str(e))
    out = capsys.readouterr().out + "".join(errors)
    for secret in [SECRET, asha, *fake.issued]:
        assert secret not in out
