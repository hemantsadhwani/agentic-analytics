"""The site's own observability view (ADR-0037): each answer carries its trace (trace_view.py),
and the Operations page reads the last 24 hours from our own table (ops.py).

Numbers and step names only: never a question, an answer, a user id or an error's message.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentic_reporting.agents.sales_chat.blocks import blocks_from_answer
from agentic_reporting.core import metrics, ops, trace_view, tracing
from agentic_reporting.core.store import open_store
from agentic_reporting.core.store.base import shard_owner

SECRET = "my secret question about Canada"
DB = Path(__file__).resolve().parents[2] / "samples" / "adventureworks.sqlite"


def span(sid, parent, name, start_ms, ms, *, status="UNSET", msg=None, **attrs):
    s = {"trace_id": "ab" * 16, "span_id": sid, "parent_span_id": parent, "name": name,
         "start_ns": int(1_000_000_000 + start_ms * 1e6), "ms": ms, "status": status,
         "attributes": attrs}
    if msg is not None:
        s["status_message"] = msg
    return s


SPANS = [
    span("r", None, "invoke_agent sales-assistant", 0, 900, **{"gen_ai.operation.name": "invoke_agent",
         "aref.input": SECRET, "user.id": "u-123", "session.id": "thread-9"}),
    span("p", "r", "invoke_agent planner", 10, 200, **{"gen_ai.operation.name": "invoke_agent",
         "aref.plan_source": "planner"}),
    span("m1", "p", "chat deepseek.v3.2", 12, 190, **{"gen_ai.operation.name": "chat",
         "gen_ai.request.model": "deepseek.v3.2", "gen_ai.usage.input_tokens": 1200,
         "gen_ai.usage.output_tokens": 100, "aref.cost_usd": 0.0011, "aref.output": "the plan text"}),
    span("a1", "r", "invoke_agent sales", 220, 300, **{"gen_ai.operation.name": "invoke_agent",
         "aref.task": "t1", "aref.status": "done"}),
    span("a2", "r", "invoke_agent documents", 225, 120, **{"gen_ai.operation.name": "invoke_agent",
         "aref.task": "t2", "aref.status": "done"}),
    span("t1", "a1", "execute_tool governed_sql", 230, 5, status="ERROR",
         msg="OperationalError: no such column: total_sales"),
    span("t2", "a2", "execute_tool document_search", 240, 60, status="ERROR",
         msg=f"Ask was '{SECRET}'", **{"gen_ai.operation.name": "execute_tool"}),
    span("g", "r", "check", 600, 1, **{"aref.kind": "guardrail"}),
]


def test_the_view_is_a_tree_in_start_order_with_totals():
    v = trace_view.view(SPANS)
    names = [(s["depth"], s["name"]) for s in v["spans"]]
    assert names == [(0, "invoke_agent sales-assistant"), (1, "invoke_agent planner"),
                     (2, "chat deepseek.v3.2"), (1, "invoke_agent sales"),
                     (2, "execute_tool governed_sql"), (1, "invoke_agent documents"),
                     (2, "execute_tool document_search"), (1, "check")]
    kinds = {s["name"]: s["kind"] for s in v["spans"]}
    assert kinds["invoke_agent sales"] == "agent" and kinds["chat deepseek.v3.2"] == "model"
    assert kinds["execute_tool document_search"] == "tool" and kinds["check"] == "guardrail"
    assert kinds["execute_tool governed_sql"] == "step"     # no operation name: a plain step
    assert (v["model_calls"], v["tokens_in"], v["tokens_out"], v["cost_usd"]) == (1, 1200, 100, 0.0011)
    assert v["total_ms"] == 900 and v["trace_id"] == "ab" * 16 and v["truncated"] == 0
    sales = next(s for s in v["spans"] if s["name"] == "invoke_agent sales")
    assert (sales["start_ms"], sales["ms"], sales["detail"]) == (220.0, 300.0, "t1 · done")


def test_the_view_never_carries_text_user_ids_or_error_messages():
    v = trace_view.view(SPANS)
    text = json.dumps(v)
    for leak in (SECRET, "u-123", "thread-9", "the plan text", "total_sales", "no such column"):
        assert leak not in text, leak
    errors = {s["name"]: s.get("error") for s in v["spans"]}
    assert errors["execute_tool governed_sql"] == "OperationalError"     # the type only
    assert errors["execute_tool document_search"] == "error"             # not a type: a word


def model_span(sid: str, agent: str, prompt: str, cost: float) -> dict:
    return span(sid, "r", "chat m", 1, 5, **{
        "gen_ai.operation.name": "chat", "gen_ai.agent.name": agent, "gen_ai.prompt.name": prompt,
        "aref.prompt_hash": "abc123def456", "aref.cost_usd": cost})


def test_model_calls_are_counted_by_agent_and_prompt():
    spans = [SPANS[0], model_span("1", "sales_chat", "sql_writer", 0.001),
             model_span("2", "sales_chat", "sql_writer", 0.002),
             model_span("3", "investigation", "planner", 0.004)]
    assert trace_view.calls_by_prompt(spans) == [
        {"agent": "sales_chat", "prompt": "sql_writer", "hash": "abc123def456", "model": None,
         "calls": 2, "cost_usd": 0.003},
        {"agent": "investigation", "prompt": "planner", "hash": "abc123def456", "model": None,
         "calls": 1, "cost_usd": 0.004}]


def test_a_model_call_without_a_stamp_is_counted_under_no_name():
    assert trace_view.calls_by_prompt(SPANS) == [
        {"agent": None, "prompt": None, "hash": None, "model": "deepseek.v3.2", "calls": 1,
         "cost_usd": 0.0011}]


def test_an_answers_row_names_the_agents_and_prompts_that_made_it():
    store = open_store("memory://")
    used = trace_view.calls_by_prompt([SPANS[0], model_span("1", "sales_chat", "answer", 0.001)])
    key = ops.record(store, {"route": "sql", "status": "answered", "calls_by_prompt": used}, seconds=1.0)
    assert ops.summary(store, cache=False)["recent"][0]["calls_by_prompt"] == used
    assert ops.record(store, {"route": "sql"}, seconds=1.0) != key       # a row without a trace still writes
    assert ops.summary(store, cache=False)["recent"][0]["calls_by_prompt"] == []


def test_an_answers_origin_is_its_own_agents_last_prompt():
    store = open_store("memory://")
    used = trace_view.calls_by_prompt([
        SPANS[0], model_span("1", "sales_chat", "sql_writer", 0.001),
        model_span("2", "sales_chat", "answer", 0.001), model_span("3", "investigation", "planner", 0.001)])
    ops.record(store, {"route": "sql", "trace": trace_view.view(SPANS), "calls_by_prompt": used}, seconds=1.0)
    origin = ops.origin(store, "ab" * 16)
    assert (origin["agent"], origin["prompt"]["name"], origin["release"]) == ("sales_chat", "answer", "local")
    assert ops.origin(store, "cd" * 16) is None


def test_a_fine_tuned_models_name_fits_a_feedback_record():
    tuned = "arn:aws:bedrock:us-east-1:123456789012:custom-model-deployment/abc"
    made = ops.origin_of({"route": "sql", "calls_by_prompt": trace_view.calls_by_prompt([
        span("1", "r", "chat m", 1, 5, **{
            "gen_ai.operation.name": "chat", "gen_ai.agent.name": "sales_chat", "gen_ai.request.model": tuned,
            "gen_ai.prompt.name": "read_request", "aref.prompt_hash": "abc123def456"})])})
    assert made["model"] == "Amazon-Nova-Micro-fine-tuned"


def test_the_view_is_capped():
    many = [SPANS[0]] + [span(f"s{i}", "r", "write_sql", i, 1) for i in range(trace_view.MAX_SPANS + 5)]
    v = trace_view.view(many)
    assert len(v["spans"]) == trace_view.MAX_SPANS and v["truncated"] == 6
    assert trace_view.view([]) is None


def test_an_answer_hands_back_its_own_trace_and_the_collector_lets_it_go(monkeypatch):
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    tracing.set_exporter(InMemorySpanExporter())
    try:
        with (metrics.answering() as m, tracing.trace("sales-assistant"),
              tracing.observation("execute_tool governed_sql", as_type="tool")):
            pass
        assert m["trace"]["spans"][0]["name"].endswith("sales-assistant")
        assert [s["depth"] for s in m["trace"]["spans"]] == [0, 1]
        assert tracing.take(m["trace"]["trace_id"]) == []          # taken once, then gone
        assert m["error"] is False and m["seconds"] >= 0
    finally:
        tracing.reset()
    with metrics.answering() as m2:                                 # tracing off: no trace
        pass
    assert m2["trace"] is None


def test_the_collector_keeps_only_the_newest_traces():
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from agentic_reporting.core.trace_export import Collector
    monkeypatch_max = Collector.MAX_TRACES
    Collector.MAX_TRACES = 2
    tracing.set_exporter(InMemorySpanExporter())
    try:
        ids = []
        for _ in range(3):
            with tracing.trace("sales-assistant"):
                ids.append(tracing.trace_id())
        assert tracing.take(ids[0]) == [] and len(tracing.take(ids[2])) == 1
    finally:
        Collector.MAX_TRACES = monkeypatch_max
        tracing.reset()


def test_rows_summary_and_one_trace_from_the_store():
    store = open_store("memory://")
    t0 = 2_000_000_000.0
    view = trace_view.view(SPANS)
    keys = [ops.record(store, {"route": "sql", "status": "answered", "cost_usd": 0.001,
                               "error": False, "trace": view}, seconds=s, now=t0 + i)
            for i, s in enumerate([1.0, 2.0, 9.0, 3.0])]
    ops.record(store, {"route": "investigate", "status": "answered", "cost_usd": 0.007,
                       "error": True, "trace": None}, seconds=20.0, now=t0 + 10)
    ops.record(store, {"route": "sql", "status": "answered"}, seconds=99.0, now=t0 - 2 * 86400)
    s = ops.summary(store, now=t0 + 60, cache=False)
    assert s["available"] is True and s["window_hours"] == 24
    assert s["totals"] == {"answers": 5, "errors": 1, "p50_s": 3.0, "p95_s": 20.0,
                           "cost_usd": 0.011, "model_calls": 4}          # the 2-day-old one is out
    assert [r["route"] for r in s["by_route"]] == ["sql", "investigate"]
    assert [r["seconds"] for r in s["slowest"]][:2] == [20.0, 9.0]
    assert s["recent"][0]["route"] == "investigate" and "trace" not in s["recent"][0]
    one = ops.trace(store, keys[2])
    assert one["seconds"] == 9.0 and one["trace"]["model_calls"] == 1
    assert one["trace"]["type"] == "trace"          # the page reads it as a Trace block (found on dev)
    assert ops.trace(store, "../etc/passwd") is None and ops.trace(store, keys[2] + "x") is None
    assert SECRET not in json.dumps(s) and SECRET not in json.dumps(one)


def test_answers_are_spread_over_partitions_and_old_rows_are_still_read():
    store = open_store("memory://")
    t0 = 2_000_000_000.0
    seen = {"route": "sql", "status": "answered", "trace": trace_view.view(SPANS)}
    keys = [ops.record(store, seen, seconds=1.0, now=t0 + i) for i in range(64)]
    per_part = [len(store.query(shard_owner(n), "ops", limit=200)) for n in range(ops.SHARDS)]
    assert sum(per_part) == 64 and max(per_part) < 24                     # no part takes most of them
    assert ops.summary(store, now=t0 + 100, cache=False)["totals"]["answers"] == 64
    assert all(ops.trace(store, k) for k in keys)
    old = "2033-05-18T03:33:10.000Z-abcdef"                               # written before the split
    store.put("org", "ops", old, {"at": old[:24], "route": "sql", "status": "answered"})
    store.put("org", "ops_trace", old, trace_view.view(SPANS))
    assert ops.trace(store, old)["key"] == old


def test_no_store_and_a_broken_store_never_raise():
    assert ops.record(None, {}, seconds=1) is None
    assert ops.summary(None, cache=False)["available"] is False

    class Broken:
        def query(self, *a, **k):
            raise OSError("down")

        def put(self, *a, **k):
            raise OSError("down")

    assert ops.record(Broken(), {"route": "sql"}, seconds=1) is None
    s = ops.summary(Broken(), cache=False)
    assert s["available"] is False and "OSError" in s["reason"]


def test_the_summary_is_cached_per_store():
    store = open_store("memory://")
    first = ops.summary(store, now=3_000_000_000.0)
    ops.record(store, {"route": "sql", "status": "answered"}, seconds=1.0, now=3_000_000_001.0)
    assert ops.summary(store, now=3_000_000_030.0) is first                         # within 60 s
    assert ops.summary(store, now=3_000_000_070.0)["totals"]["answers"] == 1        # after


def test_the_trace_block_ends_the_answer_and_a_bad_one_is_dropped():
    body = {"status": "answered", "text": "x", "question": "q", "route": "sql",
            "trace": trace_view.view(SPANS)}
    blocks = blocks_from_answer(body).blocks
    assert blocks[-1].type == "trace" and blocks[-1].model_calls == 1
    body["trace"] = {"nonsense": True}
    assert all(b.type != "trace" for b in blocks_from_answer(body).blocks)


def test_the_public_ask_carries_its_trace_and_feeds_the_operations_view(monkeypatch, tmp_path):
    if not DB.is_file():
        pytest.skip("needs samples/adventureworks.sqlite")
    pytest.importorskip("opentelemetry.sdk")
    monkeypatch.setenv("AR_TRACE_EXPORT", "log")
    monkeypatch.setenv("AR_TRACE_CONTENT", "1")           # text in the spans: still never on the page
    monkeypatch.setenv("STATE_STORE", "memory://")
    tracing.reset()
    from agentic_reporting.api.demo_api import Demo, DemoSetup, MemoryBudget
    demo = Demo(DemoSetup(DB, "fake", "fake", MemoryBudget(10, 1.0)))
    try:
        code, body = demo.ask({"question": "Sales by month, 2013"})
    finally:
        tracing.reset()
    assert code == 200 and body["trace"]["spans"][0]["depth"] == 0
    assert "Sales by month" not in json.dumps(body["trace"])
    assert blocks_from_answer(body).blocks[-1].type == "trace"
    code, s = demo.ops()
    assert code == 200 and s["available"] and s["totals"]["answers"] == 1
    key = s["recent"][0]["key"]
    code, one = demo.ops_trace(key)
    assert code == 200 and one["trace"]["trace_id"] == body["trace"]["trace_id"]
    assert demo.ops_trace("2026-01-01T00:00:00.000Z-abcdef")[0] == 404


def test_the_service_serves_both_routes_and_publishes_them():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from agentic_reporting.api import service

    class App:
        def ops(self):
            return 200, {"available": True, "window_hours": 24}

        def ops_trace(self, key):
            return (200, {"key": key}) if key == "k" else (404, {"error": "not_found"})

    with TestClient(service.create_app(get_app=App, get_web=lambda: None, verifier=None)) as c:
        assert c.get("/api/ops").json() == {"available": True, "window_hours": 24}
        assert c.get("/api/ops/trace/k").json() == {"key": "k"}
        assert c.get("/api/ops/trace/nope").status_code == 404
        paths = c.get("/openapi.json").json()["paths"]
        assert "/api/ops" in paths and "/api/ops/trace/{key}" in paths


def test_a_native_tool_pick_is_a_model_call_in_the_trace():
    """Found on dev: the forecast route picks its tool with the provider's own tool calling,
    which went past the traced wrapper, so its trace showed 0 model calls for a paid answer."""
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from agentic_reporting.core.providers.base import ToolChoice, pick_tool

    class Native:
        name, model = "bedrock-converse", "google.gemma-3-12b-it"

        def pick_tool(self, **kw):
            return ToolChoice(tool="get_forecast", arguments={"series": "total"}, path="native",
                              provider=self.name, model=self.model, input_tokens=700,
                              output_tokens=30, cost_usd=0.0000546)

    class NoNative:
        name, model = "x", "y"

    exporter = InMemorySpanExporter()
    tracing.set_exporter(exporter)
    try:
        with tracing.trace("sales-assistant"):
            choice = pick_tool(tracing.wrap(Native()), system="s", messages=[], tools=[], max_tokens=50)
        assert getattr(tracing.wrap(NoNative()), "pick_tool", None) is None    # falls back as before
    finally:
        tracing.reset()
    assert choice.tool == "get_forecast"
    model_spans = [s for s in exporter.get_finished_spans()
                   if s.attributes.get("gen_ai.operation.name") == "chat"]
    (s,) = model_spans
    assert s.attributes["gen_ai.usage.input_tokens"] == 700 and s.attributes["aref.cost_usd"] == 0.0000546
