"""Langfuse tracing (agentic_reporting/tracing.py, ADR-0009), against the real SDK, offline.

The client is a real ``Langfuse`` whose spans go to an in-memory OpenTelemetry exporter, so
these tests check what Langfuse would receive without a server or a network call. Scores go
to Langfuse's HTTP API, not to spans, so they are recorded by patching ``score_trace``.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("langfuse")

from langfuse import Langfuse  # noqa: E402
from langfuse._client.span import LangfuseObservationWrapper  # noqa: E402
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (  # noqa: E402
    InMemorySpanExporter,
)
from test_chat import NW_10, Q_NW, SCHEMA, Scripted  # noqa: E402

from agentic_reporting import tracing  # noqa: E402
from agentic_reporting.chat import ask  # noqa: E402
from agentic_reporting.providers import get_provider  # noqa: E402
from agentic_reporting.providers.fake import FactsFakeProvider  # noqa: E402
from agentic_reporting.run import main  # noqa: E402
from agentic_reporting.spec import load_spec  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SALES_SPEC = ROOT / "specs" / "sales_mbr.yaml"

TYPE = "langfuse.observation.type"
INPUT = "langfuse.observation.input"
OUTPUT = "langfuse.observation.output"
USAGE = "langfuse.observation.usage_details"
COST = "langfuse.observation.cost_details"
MODEL = "langfuse.observation.model.name"


class Traces:
    """The spans Langfuse would have received, plus the trace scores."""

    def __init__(self, client: Langfuse, exporter: InMemorySpanExporter) -> None:
        self.client, self.exporter = client, exporter
        self.scores: list[dict[str, Any]] = []

    def spans(self) -> list[Any]:
        self.client.flush()
        return list(self.exporter.get_finished_spans())

    def named(self, name: str) -> list[Any]:
        return [s for s in self.spans() if s.name == name]

    def score(self, name: str) -> list[Any]:
        return [s["value"] for s in self.scores if s["name"] == name]


@pytest.fixture
def traces(monkeypatch):
    exporter = InMemorySpanExporter()
    # A fresh public key per test: the SDK keeps one set of resources per key.
    client = Langfuse(public_key=f"pk-lf-test-{uuid.uuid4().hex}", secret_key="sk-lf-test",
                      base_url="http://127.0.0.1:9", span_exporter=exporter)
    t = Traces(client, exporter)
    monkeypatch.setattr(LangfuseObservationWrapper, "score_trace",
                        lambda self, **kw: t.scores.append(kw))
    tracing.set_client(client)
    yield t
    tracing.reset()
    client.shutdown()


def _run(tmp_path: Path, db: Path, *extra: str) -> int:
    return main(["--spec", str(SALES_SPEC), "--db", str(db), "--out", str(tmp_path / "out"),
                 "--checkpoint-db", str(tmp_path / "cp.sqlite"), "--provider", "fake", *extra])


# --- off by default ------------------------------------------------------------------------

def test_off_without_keys_returns_the_plain_provider() -> None:
    assert not tracing.enabled()
    assert isinstance(get_provider("fake"), FactsFakeProvider)


def test_keys_alone_turn_it_on_and_ar_tracing_off_wins(monkeypatch) -> None:
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-x")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-x")
    monkeypatch.setenv("AR_TRACING", "off")
    tracing.reset()
    assert not tracing.enabled()
    assert isinstance(get_provider("fake"), FactsFakeProvider)


# --- a report run --------------------------------------------------------------------------

def test_report_run_is_one_trace_with_node_spans_and_costed_generations(
        tmp_path, sales_db, traces) -> None:
    assert _run(tmp_path, sales_db, "--thread", "tr1", "--no-gate") == 0
    spans = traces.spans()
    assert len({s.context.trace_id for s in spans}) == 1           # one trace

    root = traces.named("report")[0]
    assert root.parent is None and root.attributes[TYPE] == "agent"
    assert root.attributes["session.id"] == "tr1"                  # grouped by thread

    sections = len(load_spec(SALES_SPEC).sections)
    assert len(traces.named("draft")) == sections                  # one span per section
    for name in ("load", "query_all", "check", "render", "publish"):
        assert len(traces.named(name)) == 1, name
    assert traces.named("check")[0].attributes[TYPE] == "guardrail"
    assert not traces.named("gate")                                # see ADR-0009

    gens = [s for s in spans if s.attributes.get(TYPE) == "generation"]
    assert len(gens) == sections
    for g in gens:
        usage = json.loads(g.attributes[USAGE])
        assert usage["input"] > 0 and usage["output"] > 0
        assert "total" in json.loads(g.attributes[COST])
        assert g.attributes[MODEL]
        assert INPUT in g.attributes and OUTPUT in g.attributes
        # every generation sits under a draft span, under the root
        draft = next(s for s in spans if s.context.span_id == g.parent.span_id)
        assert draft.name == "draft" and draft.parent.span_id == root.context.span_id

    assert traces.score("outcome") == ["published"]
    assert traces.score("unverified_numbers") == [0]
    assert traces.score("numbers_checked")[0] > 0


def test_gate_pause_and_approval_share_one_session(tmp_path, sales_db, traces) -> None:
    assert _run(tmp_path, sales_db, "--thread", "tr2") == 0
    assert main(["--resume", "--thread", "tr2", "--decision", "approve", "--role", "approver",
                 "--checkpoint-db", str(tmp_path / "cp.sqlite")]) == 0
    roots = traces.named("report")
    assert len(roots) == 2
    assert len({r.context.trace_id for r in roots}) == 2           # two process steps
    assert {r.attributes["session.id"] for r in roots} == {"tr2"}  # one story
    assert traces.score("outcome") == ["paused", "published"]


def test_content_switch_sends_no_prompt_or_answer_text(tmp_path, sales_db, traces,
                                                      monkeypatch) -> None:
    monkeypatch.setenv("AR_TRACE_CONTENT", "0")
    assert _run(tmp_path, sales_db, "--thread", "tr3", "--no-gate") == 0
    spans = traces.spans()
    assert spans
    assert not [s.name for s in spans if INPUT in s.attributes or OUTPUT in s.attributes]
    gens = [s for s in spans if s.attributes.get(TYPE) == "generation"]
    assert gens and all(USAGE in g.attributes and COST in g.attributes for g in gens)


# --- fail open -----------------------------------------------------------------------------

class _Broken:
    def start_as_current_observation(self, **_: Any) -> Any:
        raise RuntimeError("langfuse is down")

    def flush(self) -> None:
        raise RuntimeError("langfuse is down")


def test_a_broken_tracer_never_stops_a_report(tmp_path, sales_db, capsys) -> None:
    tracing.set_client(_Broken())
    assert _run(tmp_path, sales_db, "--thread", "tr4", "--no-gate") == 0
    assert "PUBLISHED" in capsys.readouterr().out


def test_a_provider_error_is_recorded_and_reraised_unchanged(traces) -> None:
    class Boom:
        name, model = "fake", "boom-1"

        def complete(self, **_: Any) -> Any:
            raise ValueError("model said no")

    with pytest.raises(ValueError, match="model said no"):
        tracing.wrap(Boom()).complete(system="s", messages=[], max_tokens=5)
    (gen,) = traces.named("llm.text")
    assert gen.attributes["langfuse.observation.level"] == "ERROR"
    assert "model said no" in gen.attributes["langfuse.observation.status_message"]


# --- chat ----------------------------------------------------------------------------------

def test_chat_question_is_one_trace_with_its_sql_call(tmp_path, traces) -> None:
    db = tmp_path / "aw.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(SCHEMA)
    conn.close()
    a = ask(Q_NW, db, tracing.wrap(Scripted(NW_10)), FactsFakeProvider())
    assert a.status == "answered"
    (root,) = traces.named("chat")
    assert root.parent is None
    assert json.loads(root.attributes[INPUT])["question"] == Q_NW
    meta = "langfuse.observation.metadata."          # one attribute per metadata key
    assert json.loads(root.attributes[meta + "status"]) == "answered"
    assert json.loads(root.attributes[meta + "route"]) == "sql"
    gens = [s for s in traces.spans() if s.attributes.get(TYPE) == "generation"]
    assert gens and all(g.context.trace_id == root.context.trace_id for g in gens)
    assert traces.score("answered") == [1]
