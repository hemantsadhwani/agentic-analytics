"""The Sales Control Tower over HTTP (ADR-0053): replays, cases, approvals, agents, quality, feedback.

Each route checks the shape and who may call it, then calls one function of the desk that does the work:

* ``workflows/tower/desk.py``    replay, warm-up, summary, cases, the live board
* ``agents/action/desk.py``      decision, dismiss, approvals, audit, a ticket's outcome
* ``core/agent_cards.py``, ``core/quality.py``, ``core/feedback.py``

Who calls (``Caller``): a signed-in person when the request carries a token (a bad token is 401, never
a visitor), else one visitor, named by the random session in the header ``x-visitor-session``.
These routes never touch the chat core: they run on FastAPI's thread pool (plain ``def``).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel, ValidationError
from starlette.exceptions import HTTPException

from agentic_reporting.agents.action import desk as action_desk
from agentic_reporting.api.routes.tower_models import (
    CaseDecisionRequest,
    OutcomeRequest,
    ReplayRequest,
    ThumbRequest,
)
from agentic_reporting.api.service import Problem, reply, verified
from agentic_reporting.core import agent_cards, feedback, quality
from agentic_reporting.core.identity import owner_of
from agentic_reporting.core.quality_views import AgentCards, FeedbackKept, Quality
from agentic_reporting.core.refusals import LimitReached, NotFound, NotNow
from agentic_reporting.workflows.tower import desk as tower_desk
from agentic_reporting.workflows.tower.caller import Caller
from agentic_reporting.workflows.tower.records import VISITOR, Case, CaseId, Step, TicketId
from agentic_reporting.workflows.tower.views import (
    Approvals,
    Audit,
    Board,
    CaseList,
    ReplayStarted,
    Summary,
)

router = APIRouter()
APPROVER = "approver"
SESSION_HEADER = "x-visitor-session"
SESSION = re.compile(r"[A-Za-z0-9-]{16,64}")            # random: who knows it owns the session's replays


# --- who may call -----------------------------------------------------------------------------------

def anyone(request: Request) -> Caller:
    """The signed-in person, or the visitor; 401 for a token that is not valid."""
    if request.headers.get("authorization"):
        _, _, user = verified(request)
        return Caller(owner_of(user), approver=user.has_role(APPROVER))
    session = request.headers.get(SESSION_HEADER, "")
    return Caller(VISITOR + session if SESSION.fullmatch(session) else "")


def replayer(caller: Annotated[Caller, Depends(anyone)]) -> Caller:
    """Anyone who can own a replay: a visitor must name their session."""
    if not caller.owner:
        raise HTTPException(400, f"Send the header {SESSION_HEADER}: 16 to 64 letters, digits or dashes.")
    return caller


def signed_in_only(caller: Annotated[Caller, Depends(anyone)]) -> Caller:
    """A signed-in person, or 401."""
    if not caller.signed_in:
        raise HTTPException(401, "Please sign in.")
    return caller


def approver_only(caller: Annotated[Caller, Depends(signed_in_only)]) -> Caller:
    """A signed-in approver: 401 for a visitor, 403 for anybody else."""
    if not caller.approver:
        raise HTTPException(403, "Only an approver can do this.")
    return caller


Anyone = Annotated[Caller, Depends(anyone)]
Replayer = Annotated[Caller, Depends(replayer)]
SignedIn = Annotated[Caller, Depends(signed_in_only)]
Approver = Annotated[Caller, Depends(approver_only)]


# --- how a desk's answer becomes HTTP ---------------------------------------------------------------

def answered(call: Callable[[], BaseModel], code: int = 200) -> Response:
    """What the desk says, or its refusal, in the service's shapes."""
    try:
        return reply(code, call().model_dump(mode="json"))
    except NotFound:
        return reply(404, {"error": "not_found", "message": "No such thing here."})
    except NotNow as refusal:
        return reply(409, {"error": "not_now", "message": str(refusal)})
    except LimitReached as refusal:
        return reply(429, {"error": "limit", "message": str(refusal)})


def gives(model: type[BaseModel], code: int = 200, *refusals: int) -> dict[int | str, dict[str, Any]]:
    """The answers of a route for ``/docs``: its model, and the refusals the service does not list itself."""
    return {code: {"model": model}, **{refusal: {"model": Problem} for refusal in refusals}}


# --- the tower's desk -------------------------------------------------------------------------------

@router.post("/api/tower/replay", tags=["tower"], status_code=202, responses=gives(ReplayStarted, 202),
             summary="Replay one past month of the sample data. The run is yours: nobody else sees it.")
def start_replay(req: ReplayRequest, caller: Replayer) -> Response:
    return answered(lambda: tower_desk.start_replay(caller, req.month), 202)


@router.post("/api/tower/warmup", tags=["tower"], status_code=202, responses=gives(ReplayStarted, 202),
             summary="Before a demo: wake everything and start one replay run. Approvers only.")
def warm_up(caller: Approver) -> Response:
    return answered(lambda: tower_desk.warm_up(caller), 202)


@router.get("/api/tower/summary", tags=["tower"], responses=gives(Summary),
            summary="The control room's tiles.")
def summary(caller: Anyone) -> Response:
    return answered(lambda: tower_desk.summary(caller))


@router.get("/api/tower/cases", tags=["tower"], responses=gives(CaseList),
            summary="The live cases and your own replay cases, newest first.")
def cases(caller: Anyone, status: Step | None = None) -> Response:
    return answered(lambda: tower_desk.list_cases(caller, status))


@router.get("/api/tower/cases/{case}", tags=["tower"], responses=gives(Case, 200, 404),
            summary="One whole case.")
def case(case: CaseId, caller: Anyone) -> Response:
    return answered(lambda: tower_desk.read_case(caller, case))


@router.get("/api/tower/cases/{case}/board", tags=["tower"], responses=gives(Board, 200, 404),
            summary="The live board: every step and specialist, and what each one found.")
def board(case: CaseId, caller: Anyone) -> Response:
    return answered(lambda: tower_desk.board(caller, case))


# --- the action desk --------------------------------------------------------------------------------

@router.post("/api/tower/cases/{case}/decision", tags=["tower"], responses=gives(Case, 200, 404, 409),
             summary="Approve, reject or edit the proposed ticket. Approvers only; a replay case only by "
                     "the approver who started it.")
def decide(case: CaseId, req: CaseDecisionRequest, caller: Approver) -> Response:
    try:
        decision = req.made_by(caller.owner, datetime.now(UTC))
    except ValidationError as problem:
        reason = problem.errors()[0]["msg"].removeprefix("Value error, ")
        return reply(400, {"error": "bad_request", "message": reason})
    return answered(lambda: action_desk.decide(caller, case, decision))


@router.post("/api/tower/cases/{case}/dismiss", tags=["tower"], responses=gives(Case, 200, 404, 409),
             summary="Close a case that is no real change. Approvers only.")
def dismiss(case: CaseId, caller: Approver) -> Response:
    return answered(lambda: action_desk.dismiss(caller, case))


@router.get("/api/tower/approvals", tags=["tower"], responses=gives(Approvals),
            summary="The proposed tickets that wait for a person.")
def approvals(caller: SignedIn) -> Response:
    return answered(lambda: action_desk.approvals(caller))


@router.get("/api/tower/audit", tags=["tower"], responses=gives(Audit),
            summary="Every decision: who, when, what and why.")
def audit(caller: SignedIn) -> Response:
    return answered(lambda: action_desk.audit(caller))


@router.post("/api/tower/tickets/{ticket}/outcome", tags=["tower"], responses=gives(Case, 200, 404, 409),
             summary="Close a ticket of the built-in store with its outcome. Approvers only.")
def close_ticket(ticket: TicketId, req: OutcomeRequest, caller: Approver) -> Response:
    return answered(lambda: action_desk.close_ticket(caller, ticket, req.outcome))


# --- agents, quality, feedback ----------------------------------------------------------------------

@router.get("/api/agents", tags=["quality"], responses=gives(AgentCards),
            summary="One card per agent: its job, models, prompts, limits, and its last 24 hours.")
def agents() -> Response:
    return answered(agent_cards.cards)


@router.get("/api/quality", tags=["quality"], responses=gives(Quality),
            summary="Scores per release, feedback by week, and the improvement team's results.")
def quality_page() -> Response:
    return answered(quality.view)


@router.post("/api/feedback", tags=["quality"], status_code=201, responses=gives(FeedbackKept, 201, 404),
             summary="A thumb up or down on one answer or case. No free text.")
def give_feedback(req: ThumbRequest, caller: Anyone) -> Response:
    giver = caller.owner if caller.signed_in else "visitor"
    return answered(lambda: feedback.thumb(req.signal, req.subject, giver), 201)
