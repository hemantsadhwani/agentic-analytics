"""Who is asking: the token checked, then the user, the web gate or the person on a review."""

from __future__ import annotations

from typing import Any

from fastapi import Request
from starlette.exceptions import HTTPException as StarletteHTTPException

from agentic_reporting.api.service.edge import edge_of
from agentic_reporting.core.demand_review.views import Viewer
from agentic_reporting.core.identity import NotSignedIn, User, groups_from_claim, is_google, user_from_claims
from agentic_reporting.core.tokens import bearer


class Person:
    """A signed-in person on the review routes: who, whether in the group ``demand-planner``,
    and the access token exactly as the service verified it (passed to the demand agent in one
    header, never kept, never logged)."""

    def __init__(self, token: str, claims: dict[str, Any], user: User) -> None:
        from agentic_reporting.core.demand_review.contract import PLANNER_GROUP
        self.token, self.user = token, user
        self.viewer = Viewer(user_id=user.user_id,
                             planner=PLANNER_GROUP in groups_from_claim(claims.get("cognito:groups")))

    def __repr__(self) -> str:             # never the token, even in a traceback
        return f"Person({self.user.user_id!r})"


def verified(request: Request) -> tuple[str, dict[str, Any], User]:
    """The bearer token, its verified claims and the user, or 401."""
    token = bearer(request.headers.get("authorization"))
    verifier = edge_of(request).verifier
    try:
        if verifier is None:
            raise NotSignedIn("sign-in is not set up here")
        claims = verifier.verify(token)
        user = user_from_claims(claims)
    except NotSignedIn as e:
        raise StarletteHTTPException(401, f"Please sign in ({e}).") from e
    return str(token), claims, user


def signed_in(request: Request) -> tuple[User, Any]:
    """The signed-in user and the web gate, or 401 (no valid token) or 503 (no web gate here)."""
    token, claims, user = verified(request)
    web = edge_of(request).get_web()
    if web is None:
        raise StarletteHTTPException(503, "Sign-in is not set up here.")
    if is_google(claims):          # a first name, never the e-mail (names.py, ADR-0028)
        from agentic_reporting.core.names import with_first_name
        user = with_first_name(user, web.store, token, web.userinfo, now=web.clock())
    return user, web


def person(request: Request) -> Person:
    """The signed-in person on the review routes, or 401."""
    return Person(*verified(request))
