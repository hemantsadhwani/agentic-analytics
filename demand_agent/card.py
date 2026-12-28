"""The agent card: what the agent offers and the sign-in it enforces, served to anyone.

The card is public on purpose: it is how another agent finds the skill, the two endpoints and
the sign-in rules. Everything it declares is enforced by our own code at the front door
(``door.py``); the SDK enforces none of it.

**The address comes from the request.** The function URL is not known when the function is
created (the URL needs the function first), so it is not in the environment. Each request's
host gives it: on Lambda the function URL event's ``requestContext.domainName``, which AWS
sets, not the caller (``lambda_front.py``). ``BASE_URL`` carries it to ``card_for``.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from contextvars import ContextVar

from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentProvider,
    AgentSkill,
    APIKeySecurityScheme,
    ClientCredentialsOAuthFlow,
    OAuth2SecurityScheme,
    OAuthFlows,
    SecurityRequirement,
    SecurityScheme,
    StringList,
)

from demand_agent.contracts import (
    CONTRACT_VERSION,
    SCOPE_READ,
    SCOPE_REQUEST,
    SCOPE_SIGN,
    SKILL_ID,
    USER_TOKEN_HEADER,
)

BASE_URL: ContextVar[str] = ContextVar("demand_base_url", default="http://localhost")
CARD_CACHE = "public, max-age=300"       # five minutes: the card changes only with a deploy
BINDINGS = ("JSONRPC", "HTTP+JSON")      # the A2A bindings the app serves; the first is preferred
REPO = "https://github.com/hemantsadhwani/agentic-analytics"
JSON = "application/json"
AGENT_SCHEME = "agentToken"
USER_SCHEME = "userToken"
SCOPE_WORDS = {SCOPE_REQUEST: "Open a forecast review, or cancel one",
               SCOPE_READ: "Read a review's state and verdict",
               SCOPE_SIGN: "Deliver a demand planner's decision"}
EXAMPLE = json.dumps({"kind": "forecast_review_request", "version": CONTRACT_VERSION,
                      "series_id": "total", "period": "2013-06", "trace_id": "inv-example-0001"})


def build_card(base_url: str, token_url: str, resource: str,
               bindings: tuple[str, ...] = BINDINGS) -> AgentCard:
    base = base_url.rstrip("/")
    scopes = {f"{resource}/{s}": words for s, words in SCOPE_WORDS.items()}
    card = AgentCard(
        name="Demand planning agent",
        description=("Reviews the demand forecast of one series for one month. It reads its "
                     "own forecast store, re-tests every model on its own data and writes a "
                     "verdict by code. A verdict that asks for a model review waits for a demand "
                     "planner to approve or decline it; any other is complete at once. It never "
                     "changes a production forecast."),
        version=str(CONTRACT_VERSION),
        provider=AgentProvider(organization="Demand planning (supply chain)", url=REPO),
        documentation_url=REPO,
        supported_interfaces=[
            AgentInterface(url=base, protocol_binding=binding, protocol_version="1.0")
            for binding in bindings],
        capabilities=AgentCapabilities(streaming=False, push_notifications=False,
                                       extended_agent_card=False),
        default_input_modes=[JSON],
        default_output_modes=[JSON],
        skills=[AgentSkill(
            id=SKILL_ID, name="Review a forecast",
            description=("Review the forecast of this series for this month: send one data part "
                         "(kind forecast_review_request) with a series, a month and your trace "
                         "id, never a figure. The verdict is the artifact forecast-review. A "
                         "verdict that asks for a model review ends the task at input-required: "
                         "a demand planner (not the requester) then sends a planner_decision on "
                         "the same task. Any other verdict ends it completed, with no sign-off. "
                         "A month can be reviewed again: a new request is refused while a review "
                         "of that month runs, and replaces one that still waits."),
            tags=["forecast", "demand planning", "review", "human approval"],
            examples=[EXAMPLE], input_modes=[JSON], output_modes=[JSON])],
    )
    card.security_schemes[AGENT_SCHEME].CopyFrom(SecurityScheme(
        oauth2_security_scheme=OAuth2SecurityScheme(
            description=("The calling agent's access token (OAuth2 client credentials), sent as "
                         "Authorization: Bearer. Every call except this card needs it."),
            flows=OAuthFlows(client_credentials=ClientCredentialsOAuthFlow(
                token_url=token_url, scopes=scopes)))))
    card.security_schemes[USER_SCHEME].CopyFrom(SecurityScheme(
        api_key_security_scheme=APIKeySecurityScheme(
            location="header", name=USER_TOKEN_HEADER,
            description=("The signed-in person's access token, as a Bearer value. Needed to open "
                         "a review and to sign one; a signer must be a demand planner and not the "
                         "person who asked."))))
    card.security_requirements.append(SecurityRequirement(schemes={
        AGENT_SCHEME: StringList(list=list(scopes)), USER_SCHEME: StringList()}))
    return card


def card_modifier(token_url: str, resource: str, bindings: tuple[str, ...] = BINDINGS
                  ) -> Callable[[AgentCard], Awaitable[AgentCard]]:
    """The SDK's per-request card hook: the same card, at this request's own address."""
    async def modify(card: AgentCard) -> AgentCard:
        return build_card(BASE_URL.get(), token_url, resource, bindings)
    return modify
