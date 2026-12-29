"""The managed guardrail layer (ADR-0034), with a stand-in for the ApplyGuardrail API: off by
default; a blocked message is refused; a blocked document answer falls back to a quote; a
masked one is shown masked; an outage fails open (or closed when asked); SQL answers are never
sent to it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentic_reporting.agents.sales_chat import chat
from agentic_reporting.agents.sales_chat.rag import FakeRagProvider, answer_from_documents
from agentic_reporting.core import guardrail
from agentic_reporting.data.documents import Chunk

DB = Path(__file__).resolve().parent.parent / "samples" / "adventureworks.sqlite"

PASSAGE = Chunk(id="product:road-150", source="product", title="Product model Road-150 (Road Bikes, Bikes)",
                text="The chain needs oil every month.", entities={"DimProduct.ModelName": "Road-150"})


class Client:
    """ApplyGuardrail's reply, scripted per source; records every call."""

    def __init__(self, **by_source: dict) -> None:
        self.by_source, self.calls = by_source, []

    def apply_guardrail(self, **kw):
        self.calls.append(kw)
        r = self.by_source.get(kw["source"], {"action": "NONE", "assessments": []})
        if isinstance(r, Exception):
            raise r
        return r


BLOCK = {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": "blocked"}],
         "assessments": [{"contentPolicy": {"filters": [{"type": "PROMPT_ATTACK",
                                                         "action": "BLOCKED"}]}}],
         "usage": {"contentPolicyUnits": 1}}
UNGROUNDED = {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": "blocked"}],
              "assessments": [{"contextualGroundingPolicy": {"filters": [
                  {"type": "GROUNDING", "score": 0.1, "threshold": 0.7, "action": "BLOCKED"}]}}]}
MASKED = {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": "Road-150: ask {EMAIL}."}],
          "assessments": [{"sensitiveInformationPolicy": {"piiEntities": [
              {"type": "EMAIL", "match": "x@example.com", "action": "ANONYMIZED"}]}}]}


def test_off_unless_an_id_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AR_GUARDRAIL_ID", raising=False)
    assert guardrail.get() is None
    monkeypatch.setenv("AR_GUARDRAIL_ID", "gr-123")
    monkeypatch.setenv("AR_GUARDRAIL_VERSION", "3")
    import boto3
    monkeypatch.setattr(boto3, "client", lambda *a, **k: Client())
    g = guardrail.get()
    assert (g.id, g.version, g.fail_closed) == ("gr-123", "3", False)


def test_the_verdict_reads_blocks_and_masks() -> None:
    g = guardrail.BedrockGuardrail("gr", client=Client(INPUT=BLOCK, OUTPUT=MASKED))
    v = g.check_input("hello")
    assert v.blocked and v.reasons == ["contentPolicy:PROMPT_ATTACK:blocked"]
    assert v.units == {"contentPolicyUnits": 1}
    v = g.check_answer("Road-150: ask x@example.com.", ["p"], "q")
    assert not v.blocked and v.masked == "Road-150: ask {EMAIL}."


def test_a_skipped_check_is_written_and_counted(monkeypatch, capsys) -> None:
    monkeypatch.setenv("AR_METRICS_NAMESPACE", "Test")
    guardrail.BedrockGuardrail("gr", client=Client(INPUT=RuntimeError("busy"))).check_input("my question")
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert {"event": "guardrail_skipped", "source": "INPUT", "error": "RuntimeError"} in lines
    assert any(x.get("GuardrailSkipped") == 1 for x in lines) and "my question" not in str(lines)


def test_an_outage_fails_open_unless_told_to_fail_closed() -> None:
    down = Client(INPUT=RuntimeError("throttled"))
    assert guardrail.BedrockGuardrail("gr", client=down).check_input("q").blocked is False
    assert guardrail.BedrockGuardrail("gr", client=down, fail_closed=True).check_input("q").blocked


def test_a_blocked_document_answer_falls_back_to_a_quote() -> None:
    g = guardrail.BedrockGuardrail("gr", client=Client(OUTPUT=UNGROUNDED))
    with guardrail.use(g):
        r = answer_from_documents("How often does the Road-150 chain need oil?", [PASSAGE],
                                  FakeRagProvider())
    assert r.found and r.answer_mode == "quote"
    assert r.text.startswith('From "Product model Road-150')
    sent = g.client.calls[0]["content"]
    assert [c["text"]["qualifiers"] for c in sent] == [["grounding_source"], ["query"],
                                                       ["guard_content"]]


def test_a_masked_document_answer_is_shown_masked() -> None:
    g = guardrail.BedrockGuardrail("gr", client=Client(OUTPUT=MASKED))
    with guardrail.use(g):
        r = answer_from_documents("How often does the Road-150 chain need oil?", [PASSAGE],
                                  FakeRagProvider())
    assert r.answer_mode == "model" and r.text == "Road-150: ask {EMAIL}."


@pytest.mark.skipif(not DB.is_file(), reason="needs samples/adventureworks.sqlite")
def test_a_blocked_message_is_refused_and_sql_answers_are_never_sent() -> None:
    sql_p, ans_p = chat.get_providers("fake", DB)
    blocked = guardrail.BedrockGuardrail("gr", client=Client(INPUT=BLOCK))
    with guardrail.use(blocked):
        ans = chat.ask("Internet sales in California in 2013", DB, sql_p, ans_p)
    assert ans.status == "refused" and ans.check["guard"] == "bedrock_guardrail"
    open_ = guardrail.BedrockGuardrail("gr", client=Client())
    with guardrail.use(open_):
        ans = chat.ask("Internet sales in California in 2013", DB, sql_p, ans_p)
    assert ans.status == "answered" and ans.route == "sql"
    assert [c["source"] for c in open_.client.calls] == ["INPUT"]      # the message only
