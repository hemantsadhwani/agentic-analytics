"""Every model call's span says which agent, prompt and release made it (core/stamps.py, ADR-0057)."""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("opentelemetry.sdk")
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from agentic_reporting.agents.investigation.limits import Meter, Metered
from agentic_reporting.agents.investigation.limits import caps as investigation_caps
from agentic_reporting.agents.sales_chat import rag
from agentic_reporting.agents.sales_chat.sql_writer import SQL_PROMPT
from agentic_reporting.core import metrics, prompts, stamps, tracing
from agentic_reporting.core.providers.base import ToolChoice
from agentic_reporting.core.providers.testing import FakeProvider
from agentic_reporting.data.documents import Chunk

DRAFT = prompts.load("report", "draft")


class Picker(FakeProvider):
    """A model with its own tool calling."""

    def pick_tool(self, **_: Any) -> ToolChoice:
        return ToolChoice(tool="get_forecast", arguments={}, path="native", provider="fake", model="m")


@pytest.fixture
def model_calls():
    """The attributes of every model call's span, read after the calls."""
    exporter = InMemorySpanExporter()
    tracing.set_exporter(exporter)
    yield lambda: [dict(span.attributes) for span in exporter.get_finished_spans()
                   if span.attributes.get(tracing.OPERATION) == "chat"]
    tracing.reset()


def call(provider: Any = None) -> None:
    tracing.wrap(provider or FakeProvider(["ok"])).complete(system="s", messages=[], max_tokens=5)


def test_a_call_carries_agent_prompt_hash_and_release(model_calls, monkeypatch) -> None:
    monkeypatch.setenv("AR_RELEASE", "release-abc1234")
    with tracing.using(DRAFT):
        call()
    (seen,) = model_calls()
    assert seen["gen_ai.agent.name"] == "report"
    assert seen["gen_ai.prompt.name"] == "draft"
    assert seen["aref.prompt_hash"] == DRAFT.hash
    assert seen["aref.release"] == "release-abc1234"


def test_a_tool_pick_carries_the_same_stamps(model_calls) -> None:
    with tracing.using(DRAFT):
        tracing.wrap(Picker([])).pick_tool(system="s", messages=[], tools=[], max_tokens=5)
    (seen,) = model_calls()
    assert (seen["gen_ai.agent.name"], seen["gen_ai.prompt.name"]) == ("report", "draft")
    assert seen["aref.release"] == "local"


def test_a_call_outside_using_names_only_the_release(model_calls) -> None:
    with tracing.using(DRAFT):
        pass
    call()
    (seen,) = model_calls()
    assert seen["aref.release"] == "local"
    assert not {"gen_ai.agent.name", "gen_ai.prompt.name", "aref.prompt_hash"} & set(seen)


def test_a_named_agent_keeps_its_name_when_it_runs_another_agents_prompt(model_calls) -> None:
    with tracing.using(agent="investigation"), tracing.using(DRAFT):
        call()
    (seen,) = model_calls()
    assert (seen["gen_ai.agent.name"], seen["gen_ai.prompt.name"]) == ("investigation", "draft")


def test_a_stamp_ends_when_its_call_fails() -> None:
    with pytest.raises(RuntimeError), tracing.using(DRAFT, agent="action"):
        raise RuntimeError("the model is down")
    assert set(stamps.call_stamps()) == {"aref.release"}


def test_the_documents_specialist_is_the_investigation_with_the_chats_prompt(model_calls) -> None:
    provider = Metered(tracing.wrap(rag.FakeRagProvider()), Meter(investigation_caps()))
    passage = Chunk(id="n1", source="notes", title="Chain oil", text="Oil the chain every month.")
    rag.answer_from_documents("How often does the chain need oil?", [passage], provider)
    seen = model_calls()[0]
    assert (seen["gen_ai.agent.name"], seen["gen_ai.prompt.name"]) == ("investigation", "document_answer")


def test_an_answer_hands_its_prompts_to_the_operations_record(model_calls) -> None:
    with metrics.answering() as answer, tracing.trace("sales-assistant"), tracing.using(SQL_PROMPT):
        call()
    (used,) = answer["calls_by_prompt"]
    assert (used["agent"], used["prompt"], used["calls"]) == ("sales_chat", "sql_writer", 1)


def test_an_answer_without_tracing_has_no_prompts() -> None:
    with metrics.answering() as answer:
        pass
    assert answer["calls_by_prompt"] == []
