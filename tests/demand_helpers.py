"""Shared pieces for the demand agent's own tests (ADR-0036): local keys, a task store, the app,
one HTTP call. Offline: tokens are signed with a key made in memory (``demand_agent.devkeys``)
and checked by the same ``TokenVerifier`` as in the cloud; tasks live in SQLite in memory.

Each call builds a fresh app on the same store and runs in its own event loop, as the Lambda
front door does (``lambda_front.py``: one event, one app, one ``anyio.run``).
"""

from __future__ import annotations

import asyncio
import functools
import time
import uuid
from collections.abc import Callable, Iterable
from typing import Any

import pytest

pytest.importorskip("a2a")
pytest.importorskip("jwt")

import httpx  # noqa: E402

from agentic_reporting.core.tokens import TokenVerifier  # noqa: E402
from demand_agent.app import Deps, build_app  # noqa: E402
from demand_agent.contracts import (  # noqa: E402
    Basis,
    Miss,
    ModelRow,
    Record,
    ReviewVerdict,
)
from demand_agent.devkeys import DevKeys  # noqa: E402
from demand_agent.door import Signin  # noqa: E402
from demand_agent.parts import metadata, verdict_artifact  # noqa: E402
from demand_agent.taskstore import ReviewStore, SqliteTable  # noqa: E402

AGENT, WEB, RESOURCE = "test-agent", "test-web", "test-demand"
TOKEN_URL = "https://auth.test/oauth2/token"
ALL = ("review.request", "review.read", "review.sign")
PLANNER = ("demand-planner",)
BASE = "http://agent.test"


@functools.cache
def shared_keys() -> tuple[DevKeys, DevKeys]:
    """The agent's key and a forger's key, made once per test process (RSA keys are slow)."""
    return DevKeys(), DevKeys()


class Kit:
    """One agent's sign-in, store and recorded hand-offs, and the tokens minted for it."""

    def __init__(self) -> None:
        self.keys, self.forger = shared_keys()
        self.signin = Signin(TokenVerifier(self.keys.issuer, AGENT, key_for=self.keys.key_for),
                             TokenVerifier(self.keys.issuer, WEB, key_for=self.keys.key_for),
                             RESOURCE)
        self.store = ReviewStore(SqliteTable(":memory:"))
        self.dispatched: list[tuple[str, str]] = []
        self.minted: list[str] = []

    def record(self, task_id: str, trace_id: str) -> None:
        self.dispatched.append((task_id, trace_id))

    def deps(self, dispatch: Callable[[str, str], None] | None = None, cap: int = 40) -> Deps:
        return Deps(store=self.store, dispatch=dispatch or self.record, signin=self.signin,
                    token_url=TOKEN_URL, resource=RESOURCE, daily_cap=cap)

    def keep(self, token: str) -> str:
        self.minted.append(token)
        return token

    def agent(self, scopes: Iterable[str] = ALL, **override: Any) -> str:
        return self.keep(self.keys.agent_token(AGENT, [f"{RESOURCE}/{s}" for s in scopes],
                                               **override))

    def user(self, sub: str = "alice", groups: Iterable[str] = (), **override: Any) -> str:
        return self.keep(self.keys.user_token(WEB, sub, list(groups), **override))

    def headers(self, agent: str | None = "", user: str | None = "") -> dict[str, str]:
        """``""`` = a good token (all scopes; user alice), ``None`` = no header."""
        h = {"A2A-Version": "1.0"}
        a = self.agent() if agent == "" else agent
        u = self.user() if user == "" else user
        if a is not None:
            h["Authorization"] = f"Bearer {a}"
        if u is not None:
            h["X-User-Authorization"] = f"Bearer {u}"
        return h

    def snapshot(self) -> list[tuple[str, str, bytes]]:
        """Every task in the store: id, state and its exact stored bytes."""
        out = []
        for e in self.store.table.index(time.time()):
            task = self.store.load(e.task_id)
            out.append((e.task_id, e.state, task.SerializeToString() if task else b""))
        return out


def send(app: Any, method: str, path: str, *, headers: dict[str, str] | None = None,
         json: Any = None, content: bytes | None = None, base: str = BASE) -> httpx.Response:
    async def go() -> httpx.Response:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base) as c:
            return await c.request(method, path, headers=headers, json=json, content=content)
    return asyncio.run(go())


def call(kit: Kit, method: str, path: str, *, deps: Deps | None = None,
         **kw: Any) -> httpx.Response:
    """One request to a fresh app on the kit's store."""
    return send(build_app(deps or kit.deps()), method, path, **kw)


def request_part(series: str = "total", period: str = "2013-06",
                 trace: str = "test-trace-0001") -> dict[str, Any]:
    return {"kind": "forecast_review_request", "version": 1, "series_id": series,
            "period": period, "trace_id": trace}


def message(part: dict[str, Any] | None, *, task_id: str | None = None, key: str = "taskId",
            message_id: str | None = None) -> dict[str, Any]:
    m: dict[str, Any] = {"messageId": message_id or f"m-{uuid.uuid4()}", "role": "ROLE_USER",
                         "parts": [{"data": part, "mediaType": "application/json"}] if part else []}
    if task_id is not None:
        m[key] = task_id
    return m


def decision(choice: str = "approve", comment: str = "") -> dict[str, Any]:
    return {"kind": "planner_decision", "version": 1, "decision": choice, "comment": comment}


def rpc(method: str, params: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}


def verdict_for(task_id: str, requested_by: str) -> ReviewVerdict:
    """A small, valid verdict (the numbers are not a real review's: only the shape matters)."""
    rows = [ModelRow(model_name="auto_arima", is_champion=True, is_baseline=False, wape_pct=10.0,
                     bias_pct=1.0, forecast=120.0, error_pct=20.0),
            ModelRow(model_name="naive", is_champion=False, is_baseline=True, wape_pct=12.0,
                     bias_pct=2.0, forecast=125.0, error_pct=25.0)]
    return ReviewVerdict(
        review_id=task_id, series_id="total", period="2013-06",
        record=Record(forecast_p50=120.0, p10=105.0, p90=115.0, actual=100.0, band_level=80,
                      inside_band=False, error_pct=20.0),
        champion="auto_arima", best_other="naive", gain_pct=-20.0, models=rows,
        miss=Miss(abs_error_pct=20.0, typical_abs_error_pct=10.0, times_typical=2.0,
                  closer_models=[]),
        verdict="watch", reasons=["Verdict: watch this series."],
        note="Verdict: watch this series.", note_source="code",
        basis=Basis(store_run_id="run-1", trained_through="2013-11", data_hash="h",
                    git_commit="abc", origins=["2013-05"], models=["auto_arima", "naive"]),
        requested_by=requested_by)


def open_review(kit: Kit, requester: str = "alice", series: str = "total",
                period: str = "2013-06") -> str:
    """Open a review over HTTP as ``requester``; returns the task id (SUBMITTED)."""
    r = call(kit, "POST", "/message:send",
             headers=kit.headers(user=kit.user(requester)),
             json={"message": message(request_part(series, period))})
    assert r.status_code == 200, r.text
    task = r.json()["task"]
    assert task["status"]["state"] == "TASK_STATE_SUBMITTED", task
    return task["id"]


def make_ready(kit: Kit, task_id: str) -> None:
    """Do what the worker does at the end: the verdict artifact and INPUT_REQUIRED."""
    from a2a.types import TaskState, TaskStatus

    from demand_agent.parts import agent_message

    task = kit.store.load(task_id)
    assert task is not None
    task.artifacts.append(verdict_artifact(verdict_for(task_id, metadata(task)["requestedBy"])))
    task.status.CopyFrom(TaskStatus(state=TaskState.TASK_STATE_INPUT_REQUIRED))
    task.status.message.CopyFrom(agent_message(task.id, task.context_id, text="ready"))
    assert kit.store.move(task)


def ready_review(kit: Kit, requester: str = "alice", series: str = "total",
                 period: str = "2013-06") -> str:
    task_id = open_review(kit, requester, series, period)
    make_ready(kit, task_id)
    return task_id
