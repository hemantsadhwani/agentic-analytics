"""What a visitor sees of the tuned question reader (ADR-0032): its name, never its AWS address,
and its call in the answer's trace."""

from __future__ import annotations

import json
from typing import Any

import pytest
from test_reader_wiring import (
    NOT_A_REQUEST,
    TAKINGS,
    TAKINGS_READ,
    ScriptedProvider,
    _ask,
    needs_db,
)

from agentic_reporting.agents.sales_chat.fallback import FallbackReader
from agentic_reporting.agents.sales_chat.plain_json import FakeReaderProvider, PlainJSONReader
from agentic_reporting.core import trace_view, tracing
from agentic_reporting.core.providers.model_names import shown_name

ARN = "arn:aws:bedrock:us-east-1:123456789012:custom-model-deployment/abc123"
SHOWN = "Amazon Nova Micro (fine-tuned)"


class DeployedReaderProvider(FakeReaderProvider):
    """The fake reader model under a deployed model's address."""

    name, model = "bedrock-converse", ARN


def _deployed_reader(provider: Any = None) -> FallbackReader:
    provider = provider or DeployedReaderProvider({TAKINGS: TAKINGS_READ})
    return FallbackReader(PlainJSONReader(provider), 5.0)


@pytest.mark.parametrize("model, shown", [
    (ARN, SHOWN),
    (f"bedrock-converse/{ARN}", SHOWN),
    (f"chat {ARN}", f"chat {SHOWN}"),
    (f"ValidationException: {ARN} is not ready", f"ValidationException: {SHOWN} is not ready"),
    ("google.gemma-3-12b-it", "google.gemma-3-12b-it"),
    ("fake/fake-reader", "fake/fake-reader"),
    (None, None),
])
def test_an_address_becomes_a_name_and_other_names_stay(model: str | None, shown: str | None) -> None:
    assert shown_name(model) == shown


def test_the_base_model_named_in_the_environment_is_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("READER_BASE_MODEL", "some.other-model")
    assert shown_name(ARN) == "some.other-model (fine-tuned)"


@needs_db
def test_the_public_answer_names_the_model_and_never_its_address() -> None:
    from agentic_reporting.api.demo_api import public
    answer = _ask(TAKINGS, _deployed_reader())
    assert answer.status == "answered", answer.text
    out = public(answer)
    assert SHOWN in out["understood"][0]["detail"]
    assert out["reader"]["model"] == SHOWN
    assert "arn:aws" not in json.dumps(out)


@needs_db
def test_the_readers_call_is_in_the_answers_trace_under_its_name() -> None:
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from agentic_reporting.core.trace_export import line
    exporter = InMemorySpanExporter()
    tracing.set_exporter(exporter)
    try:
        provider = tracing.wrap(DeployedReaderProvider({TAKINGS: TAKINGS_READ}))
        assert _ask(TAKINGS, _deployed_reader(provider)).status == "answered"
        spans = [line(s) for s in exporter.get_finished_spans()]
    finally:
        tracing.reset()
    assert len({s["trace_id"] for s in spans}) == 1      # the worker thread kept the trace
    block = trace_view.view(spans)
    rows = [r for r in block["spans"] if r["kind"] == "model" and r["model"] == SHOWN]
    assert len(rows) == 1 and rows[0]["name"] == f"chat {SHOWN}"
    assert "arn:aws" not in json.dumps(block)


@needs_db
def test_a_second_try_is_a_second_call_in_the_trace() -> None:
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from agentic_reporting.core.trace_export import line
    exporter = InMemorySpanExporter()
    tracing.set_exporter(exporter)
    try:
        model = ScriptedProvider(NOT_A_REQUEST, TAKINGS_READ.to_json())
        model.name, model.model = "bedrock-converse", ARN
        assert _ask(TAKINGS, _deployed_reader(tracing.wrap(model))).status == "answered"
        block = trace_view.view([line(s) for s in exporter.get_finished_spans()])
    finally:
        tracing.reset()
    assert [r["model"] for r in block["spans"] if r["kind"] == "model"][:2] == [SHOWN, SHOWN]
    assert "arn:aws" not in json.dumps(block)


def test_the_configured_reader_is_traced_when_tracing_is_on() -> None:
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from agentic_reporting.agents.sales_chat.reader import reader_from_env
    tracing.set_exporter(InMemorySpanExporter())
    try:
        reader = reader_from_env({"READER_MODEL_ID": "fake"})
        assert isinstance(reader.inner.provider, tracing.TracedProvider)
    finally:
        tracing.reset()
