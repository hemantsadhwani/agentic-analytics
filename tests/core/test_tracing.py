"""Tracing (agentic_reporting/core/tracing.py, ADR-0037), against the real OpenTelemetry SDK, offline.

Spans go to the SDK's in-memory exporter, so these tests check what CloudWatch (or the log
line) would receive without a server or a network call.
"""

from __future__ import annotations

import contextvars
import io
import json
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("opentelemetry.sdk")

from opentelemetry.sdk.trace.export.in_memory_span_exporter import (  # noqa: E402
    InMemorySpanExporter,
)
from opentelemetry.trace import SpanKind, StatusCode  # noqa: E402
from test_chat import NW_10, Q_NW, SCHEMA, Scripted  # noqa: E402

from agentic_reporting.agents.report.run import main  # noqa: E402
from agentic_reporting.agents.sales_chat.chat import ask  # noqa: E402
from agentic_reporting.core import trace_export, tracing  # noqa: E402
from agentic_reporting.core.providers import get_provider  # noqa: E402
from agentic_reporting.core.providers.fake import FactsFakeProvider  # noqa: E402
from agentic_reporting.data.spec import load_spec  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SALES_SPEC = ROOT / "specs" / "sales_mbr.yaml"

REPORT = "invoke_agent report-writer"
CHAT = "invoke_agent sales-assistant"


class Traces:
    """The spans the exporter received."""

    def __init__(self, exporter: InMemorySpanExporter) -> None:
        self.exporter = exporter

    def spans(self) -> list[Any]:
        return list(self.exporter.get_finished_spans())

    def named(self, name: str) -> list[Any]:
        return [s for s in self.spans() if s.name == name]

    def model_calls(self) -> list[Any]:
        return [s for s in self.spans() if s.attributes.get(tracing.OPERATION) == "chat"]


@pytest.fixture
def traces():
    exporter = InMemorySpanExporter()
    tracing.set_exporter(exporter)
    yield Traces(exporter)
    tracing.reset()


def _run(tmp_path: Path, db: Path, *extra: str) -> int:
    return main(["--spec", str(SALES_SPEC), "--db", str(db), "--out", str(tmp_path / "out"),
                 "--checkpoint-db", str(tmp_path / "cp.sqlite"), "--provider", "fake", *extra])


# --- off by default ------------------------------------------------------------------------

def test_off_without_a_route_returns_the_plain_provider(monkeypatch) -> None:
    monkeypatch.delenv("AR_TRACE_EXPORT", raising=False)
    tracing.reset()
    assert not tracing.enabled()
    assert isinstance(get_provider("fake"), FactsFakeProvider)
    assert tracing.trace_id() is None and tracing.traceparent() is None


def test_a_route_turns_it_on_and_ar_tracing_off_wins(monkeypatch) -> None:
    monkeypatch.setenv("AR_TRACE_EXPORT", "log")
    monkeypatch.setenv("AR_TRACING", "off")
    tracing.reset()
    assert not tracing.enabled()
    assert isinstance(get_provider("fake"), FactsFakeProvider)
    monkeypatch.delenv("AR_TRACING")
    tracing.reset()
    try:
        assert tracing.enabled()
    finally:
        tracing.reset()


def test_an_unknown_route_is_off(monkeypatch) -> None:
    monkeypatch.delenv("AR_TRACING", raising=False)
    monkeypatch.setenv("AR_TRACE_EXPORT", "somewhere")
    tracing.reset()
    try:
        assert not tracing.enabled()
    finally:
        tracing.reset()


def test_off_never_loads_the_sdk() -> None:
    """A function with tracing off pays nothing at start: the SDK is never imported."""
    out = subprocess.run(
        [sys.executable, "-c",
         "import sys\nfrom agentic_reporting.core import tracing\n"
         "assert not tracing.enabled()\n"
         "with tracing.trace('x') as t:\n    t.update(metadata={'a': 1})\n"
         "tracing.flush()\n"
         "print(sorted(m for m in sys.modules if m.startswith('opentelemetry')))"],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
        env={k: v for k, v in __import__("os").environ.items()
             if k not in ("AR_TRACE_EXPORT",)} | {"AR_TRACING": "off"})
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.strip().splitlines()[-1] == "[]"


# --- the names are the standard's ----------------------------------------------------------

def test_the_attribute_names_are_the_genai_conventions() -> None:
    conv = pytest.importorskip("opentelemetry.semconv._incubating.attributes.gen_ai_attributes")
    assert tracing.OPERATION == conv.GEN_AI_OPERATION_NAME
    assert tracing.AGENT_NAME == conv.GEN_AI_AGENT_NAME
    assert tracing.TOOL_NAME == conv.GEN_AI_TOOL_NAME
    assert tracing.PROVIDER_NAME == conv.GEN_AI_PROVIDER_NAME
    assert tracing.REQUEST_MODEL == conv.GEN_AI_REQUEST_MODEL
    assert tracing.RESPONSE_MODEL == conv.GEN_AI_RESPONSE_MODEL
    assert tracing.MAX_TOKENS == conv.GEN_AI_REQUEST_MAX_TOKENS
    assert tracing.INPUT_TOKENS == conv.GEN_AI_USAGE_INPUT_TOKENS
    assert tracing.OUTPUT_TOKENS == conv.GEN_AI_USAGE_OUTPUT_TOKENS
    assert tracing.CACHE_READ_TOKENS == conv.GEN_AI_USAGE_CACHE_READ_INPUT_TOKENS
    assert tracing.CACHE_WRITE_TOKENS == conv.GEN_AI_USAGE_CACHE_CREATION_INPUT_TOKENS
    assert not [k for k in dir(conv) if "COST" in k]      # no cost name: ours is aref.cost_usd


def test_agent_tool_and_model_spans_get_their_standard_names(traces) -> None:
    with tracing.trace("sales-assistant"):
        with (tracing.observation("sales-analyst", as_type="agent"),
              tracing.observation("governed_sql", as_type="tool")):
            pass
        with tracing.observation("number-check", as_type="guardrail"):
            pass
    by = {s.name: s for s in traces.spans()}
    assert by["invoke_agent sales-analyst"].attributes[tracing.OPERATION] == "invoke_agent"
    assert by["invoke_agent sales-analyst"].attributes[tracing.AGENT_NAME] == "sales-analyst"
    assert by["execute_tool governed_sql"].attributes[tracing.OPERATION] == "execute_tool"
    assert by["execute_tool governed_sql"].attributes[tracing.TOOL_NAME] == "governed_sql"
    assert by["number-check"].attributes[tracing.KIND] == "guardrail"
    assert tracing.OPERATION not in by["number-check"].attributes
    assert tracing.provider_name("bedrock-converse") == "aws.bedrock"
    assert tracing.provider_name("anthropic") == "anthropic"


# --- a report run --------------------------------------------------------------------------

def test_report_run_is_one_trace_with_node_spans_and_costed_model_calls(
        tmp_path, sales_db, traces) -> None:
    assert _run(tmp_path, sales_db, "--thread", "tr1", "--no-gate") == 0
    spans = traces.spans()
    assert len({s.context.trace_id for s in spans}) == 1           # one trace

    root = traces.named(REPORT)[0]
    assert root.parent is None
    assert root.attributes[tracing.OPERATION] == "invoke_agent"
    assert root.attributes[tracing.SESSION_ID] == "tr1"            # grouped by thread

    sections = len(load_spec(SALES_SPEC).sections)
    assert len(traces.named("draft")) == sections                  # one span per section
    for name in ("load", "execute_tool query_all", "check", "render", "publish"):
        assert len(traces.named(name)) == 1, name
    assert traces.named("check")[0].attributes[tracing.KIND] == "guardrail"
    assert not traces.named("gate")                                # the gate is not a step

    calls = traces.model_calls()
    assert len(calls) == sections
    for g in calls:
        assert g.kind is SpanKind.CLIENT
        assert g.name == f"chat {g.attributes[tracing.REQUEST_MODEL]}"
        assert g.attributes[tracing.INPUT_TOKENS] > 0
        assert g.attributes[tracing.OUTPUT_TOKENS] > 0
        assert tracing.COST in g.attributes
        assert g.attributes[tracing.PROVIDER_NAME]
        assert (g.attributes["gen_ai.agent.name"], g.attributes["gen_ai.prompt.name"]) == ("report", "draft")
        # every model call sits under a draft span, under the root
        draft = next(s for s in spans if s.context.span_id == g.parent.span_id)
        assert draft.name == "draft" and draft.parent.span_id == root.context.span_id

    assert root.attributes["aref.score.outcome"] == "published"
    assert root.attributes["aref.score.unverified_numbers"] == 0
    assert root.attributes["aref.score.numbers_checked"] > 0


def test_gate_pause_and_approval_share_one_session(tmp_path, sales_db, traces) -> None:
    assert _run(tmp_path, sales_db, "--thread", "tr2") == 0
    assert main(["--resume", "--thread", "tr2", "--decision", "approve", "--role", "approver",
                 "--checkpoint-db", str(tmp_path / "cp.sqlite")]) == 0
    roots = traces.named(REPORT)
    assert len(roots) == 2
    assert len({r.context.trace_id for r in roots}) == 2           # two process steps
    assert {r.attributes[tracing.SESSION_ID] for r in roots} == {"tr2"}  # one story
    assert [r.attributes["aref.score.outcome"] for r in roots] == ["paused", "published"]


def test_no_prompt_or_answer_text_unless_the_content_switch_is_on(tmp_path, sales_db, traces,
                                                                 monkeypatch) -> None:
    monkeypatch.delenv("AR_TRACE_CONTENT", raising=False)
    assert _run(tmp_path, sales_db, "--thread", "tr3", "--no-gate") == 0
    spans = traces.spans()
    assert spans
    assert not [s.name for s in spans
                if tracing.INPUT in s.attributes or tracing.OUTPUT in s.attributes]
    calls = traces.model_calls()
    assert calls and all(tracing.INPUT_TOKENS in g.attributes and tracing.COST in g.attributes
                         for g in calls)

    traces.exporter.clear()
    monkeypatch.setenv("AR_TRACE_CONTENT", "1")
    assert _run(tmp_path, sales_db, "--thread", "tr3b", "--no-gate") == 0
    calls = traces.model_calls()
    assert calls and all(tracing.INPUT in g.attributes and tracing.OUTPUT in g.attributes
                         for g in calls)


# --- fail open -----------------------------------------------------------------------------

class _Broken:
    def start_as_current_span(self, *_: Any, **__: Any) -> Any:
        raise RuntimeError("the tracer is down")


def test_a_broken_tracer_never_stops_a_report(tmp_path, sales_db, capsys) -> None:
    tracing.set_tracer(_Broken())
    try:
        assert _run(tmp_path, sales_db, "--thread", "tr4", "--no-gate") == 0
        assert "PUBLISHED" in capsys.readouterr().out
    finally:
        tracing.reset()


def test_a_provider_error_is_recorded_and_reraised_unchanged(traces) -> None:
    class Boom:
        name, model = "fake", "boom-1"

        def complete(self, **_: Any) -> Any:
            raise ValueError("model said no")

    with pytest.raises(ValueError, match="model said no"):
        tracing.wrap(Boom()).complete(system="s", messages=[], max_tokens=5)
    (gen,) = traces.named("chat boom-1")
    assert gen.status.status_code is StatusCode.ERROR
    assert "model said no" in gen.status.description
    assert gen.attributes["error.type"] == "ValueError"
    assert gen.attributes[tracing.MAX_TOKENS] == 5


# --- chat ----------------------------------------------------------------------------------

def test_chat_question_is_one_trace_with_its_sql_call(tmp_path, traces, monkeypatch) -> None:
    monkeypatch.setenv("AR_TRACE_CONTENT", "1")
    db = tmp_path / "aw.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(SCHEMA)
    conn.close()
    a = ask(Q_NW, db, tracing.wrap(Scripted(NW_10)), FactsFakeProvider())
    assert a.status == "answered"
    (root,) = traces.named(CHAT)
    assert root.parent is None
    assert json.loads(root.attributes[tracing.INPUT])["question"] == Q_NW
    assert root.attributes["aref.status"] == "answered"
    assert root.attributes["aref.route"] == "sql"
    calls = traces.model_calls()
    assert calls and all(g.context.trace_id == root.context.trace_id for g in calls)
    assert {(g.attributes["gen_ai.agent.name"], g.attributes["gen_ai.prompt.name"]) for g in calls} == {
        ("sales_chat", "sql_writer")}
    assert root.attributes["aref.score.answered"] == 1


# --- one trace across two processes (W3C trace context) --------------------------------------

def test_the_trace_header_carries_the_trace_to_another_process(traces) -> None:
    with (tracing.trace("sales-assistant"),
          tracing.observation("demand-planner", as_type="agent", kind="client") as call):
        header, tid = tracing.traceparent(), tracing.trace_id()
        caller_span = call._span.get_span_context().span_id
    assert header and tid and header.split("-")[1] == tid and len(tid) == 32

    # "The other process": nothing is current, only the header arrived.
    with tracing.remote(header), tracing.observation("demand-planner", as_type="agent", kind="server"):
        assert tracing.trace_id() == tid
    served = [s for s in traces.named("invoke_agent demand-planner") if s.kind is SpanKind.SERVER]
    (served,) = served
    assert f"{served.context.trace_id:032x}" == tid
    assert served.parent.span_id == caller_span and served.parent.is_remote


@pytest.mark.parametrize("header", [None, "", "garbage", "00-zz-zz-01", "x" * 5000])
def test_a_missing_or_bad_trace_header_starts_a_new_trace(traces, header) -> None:
    with tracing.remote(header), tracing.observation("demand-planner", as_type="agent", kind="server"):
        pass
    (span,) = traces.spans()
    assert span.parent is None


def test_a_span_opened_on_a_worker_thread_is_a_child(traces) -> None:
    """The investigation's time limit runs each task on its own thread with a copied context."""
    with tracing.trace("sales-assistant"):
        ctx = contextvars.copy_context()

        def work() -> None:
            with tracing.observation("sales-analyst", as_type="agent"):
                pass
        t = threading.Thread(target=lambda: ctx.run(work))
        t.start()
        t.join()
    root = traces.named(CHAT)[0]
    child = traces.named("invoke_agent sales-analyst")[0]
    assert child.parent.span_id == root.context.span_id


# --- where the spans go ----------------------------------------------------------------------

def test_the_log_route_writes_one_json_line_per_span() -> None:
    out = io.StringIO()
    tracing.set_exporter(trace_export.LineExporter(out))
    try:
        with (tracing.trace("sales-assistant", metadata={"route": "sql"}),
              tracing.observation("governed_sql", as_type="tool")):
            pass
    finally:
        tracing.reset()
    tool, root = (json.loads(x) for x in out.getvalue().splitlines())
    assert root["event"] == tool["event"] == "span"
    assert root["trace_id"] == tool["trace_id"] and len(root["trace_id"]) == 32
    assert tool["parent_span_id"] == root["span_id"] and root["parent_span_id"] is None
    assert root["name"] == CHAT and root["attributes"]["aref.route"] == "sql"
    assert tool["attributes"][tracing.TOOL_NAME] == "governed_sql"
    assert root["ms"] >= tool["ms"] >= 0 and root["service"]


class _Creds:
    def get_frozen_credentials(self) -> Any:
        from botocore.credentials import ReadOnlyCredentials
        return ReadOnlyCredentials("AKIDEXAMPLE", "not-a-real-secret", None)


def _otlp(sent: list[Any], status: int = 200) -> trace_export.CloudWatchOtlp:
    def send(body: bytes, headers: dict[str, str], timeout: float) -> int:
        sent.append((json.loads(body), headers, timeout))
        return status
    return trace_export.CloudWatchOtlp(
        "https://xray.ap-south-1.amazonaws.com/v1/traces", "ap-south-1",
        logs=trace_export.LogTarget("/aws/lambda/aref-test-spans", "aref-test-service"),
        credentials=_Creds(), send=send)


def _use(processor: Any) -> None:
    tracing.reset()
    tracing._install(processor)
    tracing._resolved = True


def test_the_otlp_route_holds_spans_until_flush_and_sends_them_signed() -> None:
    pytest.importorskip("botocore")
    sent: list[Any] = []
    threads = threading.active_count()
    _use(trace_export.Held(_otlp(sent)))
    try:
        with (tracing.trace("sales-assistant"),
              tracing.observation("governed_sql", as_type="tool", metadata={"rows": 12})):
            pass
        assert sent == []                                  # nothing leaves before flush
        assert threading.active_count() == threads         # and no thread was started
        tracing.flush()
        tracing.flush()                                    # nothing held: nothing sent again
    finally:
        tracing.reset()
    ((body, headers, _),) = sent
    assert headers["Content-Type"] == "application/json"
    assert headers["x-aws-log-group"] == "/aws/lambda/aref-test-spans"
    assert headers["x-aws-log-stream"] == "aref-test-service"
    assert headers["Authorization"].startswith("AWS4-HMAC-SHA256 ")
    assert "/ap-south-1/xray/aws4_request" in headers["Authorization"]
    (res,) = body["resourceSpans"]
    assert {"key": "service.name", "value": {"stringValue": tracing.service_name()}} in \
        res["resource"]["attributes"]
    spans = res["scopeSpans"][0]["spans"]
    tool = next(s for s in spans if s["name"] == "execute_tool governed_sql")
    root = next(s for s in spans if s["name"] == CHAT)
    assert tool["traceId"] == root["traceId"] and len(root["traceId"]) == 32
    assert tool["parentSpanId"] == root["spanId"] and "parentSpanId" not in root
    assert {"key": "aref.rows", "value": {"intValue": "12"}} in tool["attributes"]
    assert int(tool["endTimeUnixNano"]) >= int(tool["startTimeUnixNano"]) > 0
    assert tool["kind"] == 1


def test_a_refused_send_is_dropped_and_the_request_goes_on(caplog) -> None:
    pytest.importorskip("botocore")
    sent: list[Any] = []
    held = trace_export.Held(_otlp(sent, status=403))
    _use(held)
    try:
        with tracing.trace("sales-assistant"):
            pass
        with caplog.at_level("WARNING"):
            tracing.flush()                                # does not raise
            tracing.flush()
    finally:
        tracing.reset()
    assert len(sent) == 1                                  # tried once, not kept for a retry
    assert sum("tracing error" in r.message for r in caplog.records) == 1


def test_held_spans_are_capped() -> None:
    held = trace_export.Held(exporter=None, max_held=3)
    _use(held)
    try:
        for i in range(5):
            with tracing.observation(f"s{i}"):
                pass
    finally:
        tracing._processor = None                          # no flush: the exporter is None
        tracing.reset()
    assert [s.name for s in held._held] == ["s2", "s3", "s4"] and held.dropped == 2
