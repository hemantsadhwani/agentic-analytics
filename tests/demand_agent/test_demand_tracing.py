"""One review is one trace across both agents (ADR-0037), with nothing faked between them.

The same in-process rig as ``test_demand_interop.py``: the sales assistant's real routes and
client, the demand agent's real Lambda entry, door, SDK, store and worker. What is checked
here: the caller sends the W3C ``traceparent`` header, the door takes it only from a signed
call, the front door hands its own span to the worker, and every span of the three functions
carries one trace id, which is also the ``trace_id`` in the request and in both agents' logs.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("a2a")
pytest.importorskip("jwt")
pytest.importorskip("pandas")
pytest.importorskip("opentelemetry.sdk")

import httpx  # noqa: E402
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (  # noqa: E402
    InMemorySpanExporter,
)
from opentelemetry.trace import SpanKind  # noqa: E402
from test_demand_interop import ASHA, DB, RAVI, SIGNED, World, ask, decide, read  # noqa: E402

from agentic_reporting.core import tracing  # noqa: E402
from demand_agent import lambda_front, worker  # noqa: E402
from demand_agent.app import Deps  # noqa: E402
from eval.demand_wire import AGENT_URL, FunctionUrl  # noqa: E402

pytestmark = pytest.mark.skipif(not DB.is_file(), reason="needs samples/adventureworks.sqlite")

SALES, PLANNER = "invoke_agent sales-assistant", "invoke_agent demand-planner"


class Traced(World):
    """The interop world, with the hand-off to the worker as the Lambda makes it: the event
    the front door builds (``lambda_front.worker_event``), run by ``worker.run_event``."""

    def __init__(self) -> None:
        super().__init__()
        self.events: list[dict[str, Any]] = []
        old = self.network.deps
        self.network = FunctionUrl(Deps(
            store=old.store, signin=old.signin, token_url=old.token_url, resource=old.resource,
            dispatch=lambda task_id, trace: self.events.append(
                lambda_front.worker_event(task_id, trace))))
        self.wire = httpx.Client(transport=self.network, base_url=AGENT_URL)
        self.reviews = self.sales_side(self.records)
        self.site = self.site_for(self.reviews)

    def run_worker(self) -> list[str]:
        done = [worker.run_event(e, self.worker) for e in self.events]
        self.events.clear()
        return done


@pytest.fixture
def spans():
    exporter = InMemorySpanExporter()
    tracing.set_exporter(exporter)
    yield lambda: list(exporter.get_finished_spans())
    tracing.reset()


def hexid(span: Any) -> str:
    return f"{span.context.trace_id:032x}"


def test_one_review_is_one_trace_across_three_functions(spans, capsys) -> None:
    w = Traced()
    opened = ask(w, w.person(ASHA, "demand-planner"), *SIGNED)   # a review that waits to be signed
    rid, trace = opened["id"], opened["trace_id"]
    (event,) = w.events
    assert event["task_id"] == rid and event["trace_id"] == trace
    assert event["traceparent"].split("-")[1] == trace          # the hand-off carries the trace
    assert w.run_worker() == ["TASK_STATE_INPUT_REQUIRED"]

    got = spans()
    mine = [s for s in got if hexid(s) == trace]
    by_id = {s.context.span_id: s for s in mine}

    # the sales assistant: its root, then its call to the other agent (a CLIENT span)
    (root,) = [s for s in mine if s.name == SALES]
    assert root.parent is None and root.attributes["aref.action"] == "open_review"
    assert root.attributes["aref.task"] == rid
    (call,) = [s for s in mine if s.name == PLANNER and s.kind is SpanKind.CLIENT]
    assert call.parent.span_id == root.context.span_id

    # the demand agent's front door: a SERVER span whose parent is the caller's span, remote
    (door,) = [s for s in mine if s.name == PLANNER and s.kind is SpanKind.SERVER]
    assert door.parent.span_id == call.context.span_id and door.parent.is_remote
    assert door.attributes["aref.caller"] == "sales-assistant"

    # the worker, later: a CONSUMER span whose parent is the door's span, remote
    (work,) = [s for s in mine if s.name == PLANNER and s.kind is SpanKind.CONSUMER]
    assert work.parent.span_id == door.context.span_id and work.parent.is_remote
    assert work.attributes["aref.task"] == rid
    assert work.attributes["aref.state"] == "TASK_STATE_INPUT_REQUIRED"

    # inside the worker: both integrity checks, one backtest per model, the verdict by code
    inside = {s.name for s in mine if s.parent is not None
              and s.parent.span_id == work.context.span_id}
    assert {"data_hash", "reproduce_forecast", "execute_tool backtest", "verdict", "note"} <= inside
    backtests = [s for s in mine if s.name == "execute_tool backtest"]
    assert len(backtests) == 8 and len({s.attributes["aref.model"] for s in backtests}) == 8
    (verdict,) = [s for s in mine if s.name == "verdict"]
    assert verdict.attributes["aref.by"] == "code" and verdict.attributes["aref.verdict"] == "re_evaluate"
    assert by_id[verdict.parent.span_id] is work

    # the trace id of the spans is the trace id of both agents' log lines
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
    joined = {x["event"] for x in lines if x.get("trace_id") == trace}
    assert {"demand_review_opened", "demand_opened", "demand_dispatched",
            "demand_worker_started", "demand_worker_ready"} <= joined
    assert not [s for s in got if tracing.INPUT in s.attributes]   # no text in any span

    # the planner's signature is a later request: its own trace, which names this review
    signed = decide(w, rid, w.person(RAVI, "demand-planner"))
    assert signed.status_code == 200, signed.text
    later = [s for s in spans() if s.attributes.get("aref.action") == "sign_review"]
    (sign,) = later
    assert hexid(sign) != trace and sign.attributes["aref.review_trace_id"] == trace
    assert sign.attributes["aref.task"] == rid
    served = [s for s in spans() if hexid(s) == hexid(sign) and s.kind is SpanKind.SERVER]
    assert len(served) == 1                                      # the door joined that trace too


def test_a_read_makes_no_span_and_carries_no_trace_header(spans) -> None:
    w = Traced()
    opened = ask(w, w.person(ASHA, "demand-planner"))
    assert w.run_worker() == ["TASK_STATE_COMPLETED"]
    before = len(spans())
    assert read(w, opened["id"])["state"] == "completed"
    assert len(spans()) == before


def test_an_unsigned_call_cannot_join_or_start_a_trace(spans) -> None:
    w = Traced()
    forged = "00-" + "ab" * 16 + "-" + "cd" * 8 + "-01"
    r = w.wire.post("/message:send", headers={"traceparent": forged, "A2A-Version": "1.0"},
                    json={"message": {"messageId": "m-1", "role": "ROLE_USER", "parts": []}})
    assert r.status_code == 401
    assert spans() == []                                         # refused before any span


def test_with_tracing_off_the_review_keeps_a_random_trace_id_and_the_old_event() -> None:
    tracing.reset()
    w = Traced()
    opened = ask(w, w.person(ASHA, "demand-planner"))
    (event,) = w.events
    assert event == {"task_id": opened["id"], "trace_id": opened["trace_id"]}
    assert len(opened["trace_id"]) == 32
    assert w.run_worker() == ["TASK_STATE_COMPLETED"]
