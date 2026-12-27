"""Long investigations over HTTP (ADR-0049), for signed-in people only.

    POST   /api/me/long                 {"question", "metric"?}    -> 202: the job
    GET    /api/me/long                 yours, and what waits for you as an approver
    GET    /api/me/long/{id}            one job as it is now
    POST   /api/me/long/{id}/cancel     stop your own
    POST   /api/me/long/{id}/decision   {"decision", "note"?}      -> approve or reject
    GET    /api/me/cases                the past cases that came from you
    GET    /api/me/cases/{id}           one past case, if you may read its data now
    DELETE /api/me/cases/{id}           delete your own

``LONG_INVESTIGATIONS`` off: none of these exist, so they answer 404 as any unknown path does.
Every rule is ``long_investigation.desk``'s. Only the start touches the chat core (it reads the
question as the chat does); the others run on FastAPI's thread pool.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from agentic_reporting.approval import NOTE_CHARS, NotAllowed
from agentic_reporting.demo_api import MAX_QUESTION
from agentic_reporting.long_investigation import rules
from agentic_reporting.long_investigation.desk import Caller, Desk, NotFound, Refused
from agentic_reporting.long_investigation.question import Reader
from agentic_reporting.long_investigation.views import LongJob, LongJobs, LongRefused, PastCase, PastCases
from agentic_reporting.service import Problem, edge_of, flush_traces, reply, signed_in, verified

router = APIRouter(tags=["long"])
NO_CONTROLS = r"^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+$"
LISTED: dict[int | str, dict[str, Any]] = {200: {"model": LongJobs}}
JOB: dict[int | str, dict[str, Any]] = {200: {"model": LongJob}, 404: {"model": Problem},
                                        409: {"model": LongRefused}}
CASE: dict[int | str, dict[str, Any]] = {200: {"model": PastCase}, 404: {"model": Problem}}


class LongStartRequest(BaseModel):
    """A "why did it change" question. Who asks comes from the token."""
    model_config = ConfigDict(extra="ignore")
    question: str = Field(min_length=1, max_length=MAX_QUESTION, pattern=NO_CONTROLS,
                          examples=["Why did total sales fall in December 2013?"])
    metric: str | None = Field(default=None, max_length=64,
                               description="A governed metric name: the reply to a clarifying question.")


class LongDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    decision: Literal["approve", "reject"]
    note: str = Field(default="", max_length=NOTE_CHARS)


def routers() -> list[APIRouter]:
    """This router, or none while the feature is off."""
    return [router] if rules.enabled() else []


class Visitor:
    """The signed-in person, the desk, and the web gate the desk belongs to."""

    def __init__(self, request: Request) -> None:
        user, self.web = signed_in(request)
        claims = verified(request)[1]
        self.caller = Caller(user, str(claims.get("username") or user.user_id))
        self.desk: Desk = self.web.desk()


VISITOR = Depends(Visitor)


def _answered(call: Callable[[], BaseModel], code: int = 200) -> Response:
    """What the desk says, or its refusal, in the service's shapes."""
    try:
        return reply(code, call().model_dump(mode="json"))
    except NotFound:
        return reply(404, {"error": "not_found", "message": "No such thing here."})
    except NotAllowed as e:
        return reply(403, {"error": "forbidden", "message": f"{e}. Nothing was recorded."})
    except Refused as e:
        return reply(e.status, LongRefused(error=e.error, message=e.message, options=e.options,
                                           job=e.job).model_dump(mode="json"))


@router.post("/api/me/long", status_code=202, summary="Start a long investigation. One runs at a time "
             "for each person.", responses={202: {"model": LongJob}, 404: {"model": Problem},
                                            409: {"model": LongRefused}, 422: {"model": LongRefused},
                                            502: {"model": LongRefused}})
async def start(req: LongStartRequest, request: Request, visitor: Visitor = VISITOR) -> Response:
    edge = edge_of(request)
    question = " ".join(req.question.split())
    try:
        return await edge.on_core(lambda: _start(visitor, question, req.metric, edge.get_app()))
    finally:
        flush_traces()


def _start(visitor: Visitor, question: str, metric: str | None, app: Any) -> Response:
    if not app.enabled:
        return reply(503, {"error": "paused", "message": "The demo is paused by its owner."})
    desk, caller = visitor.desk, visitor.caller
    allowed, wait = visitor.web.limiter.allow(caller.owner, "long", desk.limits.per_minute, 60)
    if not allowed:
        return reply(429, {"error": "limit", "message": f"Too many tries. Wait {wait} seconds."})
    return _answered(lambda: desk.start(caller, question, metric, Reader(app.db, app.sql_p, app.ans_p)), 202)


@router.get("/api/me/long", summary="Your long investigations, and those that wait for you.",
            responses=LISTED)
def jobs(visitor: Visitor = VISITOR) -> Response:
    return _answered(lambda: visitor.desk.list(visitor.caller))


@router.get("/api/me/long/{job}", summary="One long investigation as it is now.", responses=JOB)
def job(job: str, visitor: Visitor = VISITOR) -> Response:
    return _answered(lambda: visitor.desk.view(visitor.caller, job))


@router.post("/api/me/long/{job}/cancel", summary="Stop your own long investigation.", responses=JOB)
def cancel(job: str, visitor: Visitor = VISITOR) -> Response:
    return _answered(lambda: visitor.desk.cancel(visitor.caller, job))


@router.post("/api/me/long/{job}/decision", responses=JOB,
             summary="Approve or reject an answer that waits. Approvers only.")
def decision(job: str, req: LongDecisionRequest, visitor: Visitor = VISITOR) -> Response:
    return _answered(lambda: visitor.desk.decide(visitor.caller, job, req.decision, req.note))


@router.get("/api/me/cases", summary="The past cases that came from you.",
            responses={200: {"model": PastCases}})
def cases(visitor: Visitor = VISITOR) -> Response:
    return _answered(lambda: visitor.desk.my_cases(visitor.caller))


@router.get("/api/me/cases/{case}", summary="One past case, if you may read its data now.", responses=CASE)
def case(case: str, visitor: Visitor = VISITOR) -> Response:
    return _answered(lambda: visitor.desk.case(visitor.caller, case))


@router.delete("/api/me/cases/{case}", summary="Delete a past case that came from you.",
               responses={200: {"model": PastCases}, 404: {"model": Problem}})
def delete_case(case: str, visitor: Visitor = VISITOR) -> Response:
    def delete() -> BaseModel:
        visitor.desk.delete_case(visitor.caller, case)
        return visitor.desk.my_cases(visitor.caller)
    return _answered(delete)
