"""Forecast reviews by the demand-planning agent (ADR-0036): HTTP and state store only.

These routes never touch the chat core: they run on FastAPI's thread pool (plain ``def``),
because nothing they touch is tied to a thread (see ``demand_review``). ``DEMAND_ENABLED``
off: the reads say ``available: false`` and nothing is called; the writes answer 503. Who may
sign a review is the agent's rule: the service only requires a sign-in and passes the agent's
403 through with its code.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response

from agentic_reporting.api.service import (
    PERIOD,
    REVIEW_ID,
    SERIES,
    Edge,
    Person,
    Problem,
    ReviewDecisionRequest,
    ReviewOpenRequest,
    edge_of,
    flush_traces,
    person,
    reply,
)
from agentic_reporting.core.demand_review import (
    AgentNotFound,
    AgentRefused,
    AgentUnavailable,
    DailyLimit,
    NoSuchReview,
    NotAvailable,
    ReviewAsk,
)
from agentic_reporting.core.demand_review.views import ReviewEnvelope, ReviewList, Viewer

router = APIRouter()
signed_in_person = Depends(person)

NOT_AVAILABLE = {"error": "not_set_up", "message": "Forecast reviews are not available here."}
REFUSED_WORDS = {"not_a_planner": "Only a demand planner can sign a review.",
                 "four_eyes": "You asked for this review, so another person must sign it."}
ENVELOPE_OR_LIST = {200: {"model": ReviewEnvelope | ReviewList}}
ENVELOPE = {200: {"model": ReviewEnvelope}, 404: {"model": Problem}}


def _series_q() -> Any:
    return Query(default=None, pattern=SERIES, examples=["total"])


def _period_q() -> Any:
    return Query(default=None, pattern=PERIOD, examples=["2013-06"])


@router.get("/api/reviews", tags=["reviews"], responses=ENVELOPE_OR_LIST,
            summary="Forecast reviews by the demand-planning agent. With series_id and period: "
                    "the newest review of that month, or null. Without: the 10 newest, from our "
                    "own records (no call to the agent).")
def reviews_public(request: Request, series_id: str | None = _series_q(),
                   period: str | None = _period_q()) -> Response:
    return review_call(lambda: lookup(edge_of(request), series_id, period, Viewer()))


@router.get("/api/reviews/{review}", tags=["reviews"], responses=ENVELOPE,
            summary="One review the sales assistant knows. Finished: from our record, no call.")
def review_public(review: str, request: Request) -> Response:
    return review_call(lambda: one(edge_of(request), review, Viewer()))


@router.get("/api/me/reviews", tags=["reviews"], responses=ENVELOPE_OR_LIST,
            summary="The same as /api/reviews, with your own flags (asked by you, can you sign).")
def reviews_me(request: Request, series_id: str | None = _series_q(),
               period: str | None = _period_q(), caller: Person = signed_in_person) -> Response:
    return review_call(lambda: lookup(edge_of(request), series_id, period, caller.viewer))


@router.get("/api/me/reviews/{review}", tags=["reviews"], responses=ENVELOPE,
            summary="One review, with your own flags.")
def review_me(review: str, request: Request, caller: Person = signed_in_person) -> Response:
    return review_call(lambda: one(edge_of(request), review, caller.viewer))


@router.post("/api/me/reviews", tags=["reviews"], status_code=202,
             responses={202: {"model": ReviewEnvelope}, 409: {"model": Problem},
                        502: {"model": Problem}},
             summary="Ask the demand-planning agent to review one series and month (A2A). "
                     "At most 10 a day per person through this service.")
def review_open(req: ReviewOpenRequest, request: Request, caller: Person = signed_in_person) -> Response:
    try:
        return review_call(lambda: open_review(edge_of(request), caller, req))
    finally:
        flush_traces()


@router.post("/api/me/reviews/{review}/decision", tags=["reviews"],
             responses={200: {"model": ReviewEnvelope}, 404: {"model": Problem},
                        409: {"model": Problem}, 502: {"model": Problem}},
             summary="A demand planner approves or declines. The agent checks the planner group "
                     "and that the signer is not the person who asked.")
def review_decision(review: str, req: ReviewDecisionRequest, request: Request,
                    caller: Person = signed_in_person) -> Response:
    try:
        return review_call(lambda: decide_review(edge_of(request), caller, review, req))
    finally:
        flush_traces()


# --- what the routes do ------------------------------------------------------------------------

def review_call(fn: Callable[[], tuple[int, dict[str, Any]]]) -> Response:
    """One review action; the package's errors become the service's one error shape."""
    try:
        return reply(*fn())
    except NotAvailable:
        return reply(503, NOT_AVAILABLE)
    except DailyLimit as e:
        return reply(429, {"error": "limit", "message": f"You have asked for {e.args[0]} "
                           "reviews today, the most allowed. It resets at 00:00 UTC."})
    except (NoSuchReview, AgentNotFound):
        return reply(404, {"error": "not_found", "message": "No such review."})
    except AgentRefused as e:
        return reply(*refused(e))
    except AgentUnavailable:
        return reply(502, {"error": "agent_unavailable", "message": "The demand-planning agent "
                           "did not answer. Try again in a minute."})


def refused(e: AgentRefused) -> tuple[int, dict[str, Any]]:
    """The agent's refusal: its 403 passed through with its code, 409 for a finished review,
    else 502."""
    if e.status == 403:
        return 403, {"error": e.code, "message": REFUSED_WORDS.get(
            e.code, "The demand-planning agent refused this request.")}
    if e.code == "finished":
        return 409, {"error": "finished", "message": "This review is already finished."}
    return 502, {"error": "agent_refused",
                 "message": "The demand-planning agent did not accept this request."}


def lookup(edge: Edge, series_id: str | None, period: str | None,
           viewer: Viewer) -> tuple[int, dict[str, Any]]:
    """The newest review of one series and month (both given), or the newest reviews (neither)."""
    if (series_id is None) != (period is None):
        return 400, {"error": "bad_request", "message": "Send both series_id and period, or neither."}
    many = series_id is None
    reviews = edge.get_reviews()
    if reviews is None or not reviews.available():
        return 200, ({"available": False, "reviews": []} if many else
                     {"available": False, "review": None})
    if many:
        return 200, ReviewList(available=True, reviews=reviews.recent(viewer)).model_dump(mode="json")
    view = reviews.find(series_id, period, viewer)
    return 200, ReviewEnvelope(available=True, review=view).model_dump(mode="json")


def one(edge: Edge, review: str, viewer: Viewer) -> tuple[int, dict[str, Any]]:
    """One review the sales assistant knows, by its id."""
    reviews = edge.get_reviews()
    if reviews is None or not reviews.available():
        return 200, {"available": False, "review": None}
    if not re.fullmatch(REVIEW_ID, review):
        raise NoSuchReview(review)
    return 200, ReviewEnvelope(available=True, review=reviews.one(review, viewer)).model_dump(mode="json")


def ready(edge: Edge) -> Any:
    """The forecast reviews, or ``NotAvailable`` while the feature is off here."""
    reviews = edge.get_reviews()
    if reviews is None:
        raise NotAvailable("off")
    return reviews


def open_review(edge: Edge, caller: Person, req: ReviewOpenRequest) -> tuple[int, dict[str, Any]]:
    """Ask the agent for a review: 202 with the review as it stands."""
    ask = ReviewAsk(req.series_id, req.period, req.investigation_id, again=req.again)
    view = ready(edge).open(caller.viewer, caller.token, ask)
    return 202, ReviewEnvelope(available=True, review=view).model_dump(mode="json")


def decide_review(edge: Edge, caller: Person, review: str,
                  req: ReviewDecisionRequest) -> tuple[int, dict[str, Any]]:
    """Deliver a planner's decision: 200 with the review as it stands."""
    if not re.fullmatch(REVIEW_ID, review):
        raise NoSuchReview(review)
    view = ready(edge).decide(caller.viewer, caller.token, review, req.decision, req.comment)
    return 200, ReviewEnvelope(available=True, review=view).model_dump(mode="json")
