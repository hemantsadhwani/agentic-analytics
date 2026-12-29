"""Behind the web gate (ADR-0025): your threads and what is remembered for you, and the report
gate (queue a run, read the runs, decide). Every rule is ``web_api.Web``'s; these routes only
pass the signed-in user through. They run on FastAPI's thread pool (plain ``def``)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import Response

from agentic_reporting.api.service import DecisionRequest, RunRequest, reply, signed_in
from agentic_reporting.core.identity import User

router = APIRouter()


@router.get("/api/me/threads", tags=["me"], summary="Your threads, newest first.")
def me_threads(who: tuple[User, Any] = Depends(signed_in)) -> Response:
    return reply(*who[1].threads(who[0]))


@router.get("/api/me/threads/{thread}", tags=["me"], summary="One of your threads, turn by turn.")
def me_thread(thread: str, who: tuple[User, Any] = Depends(signed_in)) -> Response:
    return reply(*who[1].thread(who[0], thread))


@router.get("/api/me/memory", tags=["me"], summary="What is remembered for you.")
def me_memory(who: tuple[User, Any] = Depends(signed_in)) -> Response:
    return reply(*who[1].memory(who[0]))


@router.post("/api/reports/run", tags=["reports"], status_code=202,
             summary="Queue a report run. It pauses at the human gate.")
def report_run(req: RunRequest, who: tuple[User, Any] = Depends(signed_in)) -> Response:
    return reply(*who[1].run(who[0], req.model_dump()))


@router.get("/api/reports", tags=["reports"], summary="Recent report runs (shared by the team).")
def reports(who: tuple[User, Any] = Depends(signed_in)) -> Response:
    return reply(*who[1].reports(who[0]))


@router.get("/api/reports/{thread}", tags=["reports"], summary="One run: status, checks, its page.")
def report(thread: str, who: tuple[User, Any] = Depends(signed_in)) -> Response:
    return reply(*who[1].report(who[0], thread))


@router.post("/api/reports/{thread}/decision", tags=["reports"],
             summary="Approve or reject at the gate. Approvers only; not the person who started it.")
def decision(thread: str, req: DecisionRequest,
             who: tuple[User, Any] = Depends(signed_in)) -> Response:
    return reply(*who[1].decision(who[0], thread, req.model_dump(exclude_none=True)))
