"""The demand agent's card (``demand_agent/card.py``, ADR-0036), as served at the well-known path.

The card is public and is how another agent finds the skill, both bindings and the sign-in.
It must validate against the A2A SDK's own ``AgentCard`` type, so any A2A client can read it.
"""

from __future__ import annotations

import pytest
from demand_helpers import BASE, RESOURCE, TOKEN_URL, Kit, call, send

from demand_agent.app import build_app
from demand_agent.card import AGENT_SCHEME, CARD_CACHE, USER_SCHEME, build_card
from demand_agent.contracts import SCOPE_TOWER, SCOPES, SKILL_ID, USER_TOKEN_HEADER
from demand_agent.door import CARD_PATH

REQUIRED = ("name", "description", "version", "supportedInterfaces", "capabilities",
            "defaultInputModes", "defaultOutputModes", "skills")


@pytest.fixture(scope="module")
def served() -> tuple[dict, dict]:
    r = call(Kit(), "GET", CARD_PATH)
    assert r.status_code == 200
    return r.json(), dict(r.headers)


def test_the_card_has_every_required_field(served) -> None:
    card, _ = served
    for k in REQUIRED:
        assert card.get(k), k
    assert card["defaultInputModes"] == ["application/json"]
    assert card["defaultOutputModes"] == ["application/json"]


def test_both_bindings_are_offered_at_the_requests_own_base_url(served) -> None:
    card, _ = served
    got = {(i["protocolBinding"], i["url"], i["protocolVersion"]) for i in card["supportedInterfaces"]}
    assert got == {("JSONRPC", BASE, "1.0"), ("HTTP+JSON", BASE, "1.0")}


def test_each_request_gets_its_own_address() -> None:
    app = build_app(Kit().deps())
    a = send(app, "GET", CARD_PATH, base="https://one.example").json()
    b = send(app, "GET", CARD_PATH, base="http://two.example:8770").json()
    assert {i["url"] for i in a["supportedInterfaces"]} == {"https://one.example"}
    assert {i["url"] for i in b["supportedInterfaces"]} == {"http://two.example:8770"}


def test_no_streaming_no_push_no_extended_card(served) -> None:
    caps = served[0]["capabilities"]
    assert not caps.get("streaming") and not caps.get("pushNotifications")
    assert not caps.get("extendedAgentCard")


def test_one_skill_review_forecast(served) -> None:
    skills = served[0]["skills"]
    assert [s["id"] for s in skills] == [SKILL_ID] == ["review-forecast"]
    assert skills[0]["inputModes"] == ["application/json"]
    assert "forecast_review_request" in skills[0]["examples"][0]


def test_the_card_tells_both_endings_and_that_a_month_can_be_reviewed_again(served) -> None:
    card = served[0]
    skill = card["skills"][0]["description"]
    assert "input-required" in skill and "planner_decision" in skill        # the one that waits
    assert "ends it completed, with no sign-off" in skill                    # every other verdict
    assert "A month can be reviewed again" in skill
    assert "refused while a review of that month runs" in skill
    assert "replaces one that still waits" in skill
    assert "waits for a demand planner" in card["description"]
    assert "any other is complete at once" in card["description"]


def test_two_security_schemes(served) -> None:
    schemes = served[0]["securitySchemes"]
    assert set(schemes) == {AGENT_SCHEME, USER_SCHEME}
    flow = schemes[AGENT_SCHEME]["oauth2SecurityScheme"]["flows"]["clientCredentials"]
    assert flow["tokenUrl"] == TOKEN_URL
    assert set(flow["scopes"]) == {f"{RESOURCE}/{s}" for s in SCOPES}
    key = schemes[USER_SCHEME]["apiKeySecurityScheme"]
    assert key["location"] == "header" and key["name"] == USER_TOKEN_HEADER


def test_a_call_for_a_person_needs_both_tokens(served) -> None:
    for_a_person = served[0]["securityRequirements"][0]["schemes"]
    assert set(for_a_person) == {AGENT_SCHEME, USER_SCHEME}
    assert set(for_a_person[AGENT_SCHEME]["list"]) == {f"{RESOURCE}/{s}" for s in SCOPES if s != SCOPE_TOWER}
    assert not for_a_person[USER_SCHEME].get("list")


def test_the_tower_needs_its_own_scope_and_no_person(served) -> None:
    reqs = served[0]["securityRequirements"]
    assert len(reqs) == 2
    assert reqs[1]["schemes"] == {AGENT_SCHEME: {"list": [f"{RESOURCE}/{SCOPE_TOWER}"]}}


def test_the_card_is_cached_five_minutes(served) -> None:
    _, headers = served
    assert headers["cache-control"] == CARD_CACHE == "public, max-age=300"
    assert headers["content-type"].startswith("application/json")


def test_the_served_card_validates_against_the_sdks_agent_card(served) -> None:
    from a2a.types import AgentCard
    from google.protobuf.json_format import ParseDict

    card = ParseDict(served[0], AgentCard())            # unknown fields raise
    assert card == build_card(BASE, TOKEN_URL, RESOURCE)
    assert card.name == "Demand planning agent"
