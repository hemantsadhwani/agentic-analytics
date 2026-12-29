"""Liveness, the chat core's health, and the public Operations view (ops.py): numbers and step
names, never text or users."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from agentic_reporting.api.service import edge_of, reply
from agentic_reporting.core import demand_review

router = APIRouter()


@router.get("/healthz", tags=["ops"], summary="Liveness: the process answers. Builds nothing.")
async def healthz() -> dict[str, Any]:
    return {"ok": True}


@router.get("/api/health", tags=["ops"], summary="The chat core: model and today's budget.")
async def health(request: Request) -> Response:
    edge = edge_of(request)
    code, body = await edge.on_core(lambda: edge.get_app().health())
    if isinstance(body, dict):              # no network call: card_ok is None until first use
        body["demand"] = demand_review.health(edge.get_reviews())
    return reply(code, body)


@router.get("/api/ops", tags=["ops"],
            summary="The last 24 hours of answers: counts, time, model cost, slowest and newest.")
async def ops(request: Request) -> Response:
    edge = edge_of(request)
    code, body = await edge.on_core(lambda: edge.get_app().ops())
    return reply(code, body)


@router.get("/api/ops/trace/{key}", tags=["ops"],
            summary="One answer's trace as a tree: names, times, tokens and cost only.")
async def ops_trace(key: str, request: Request) -> Response:
    edge = edge_of(request)
    code, body = await edge.on_core(lambda: edge.get_app().ops_trace(key))
    return reply(code, body)
