"""The graph route (ADR-0030): which questions go to the knowledge graph, and how they are answered.

The routing rule needs only the entity spec, so those tests run everywhere. The answer tests
build the graph schema from the ontology (``rdflib``) and resolve names on AdventureWorks; they
run in the CI ``graphdb`` job. The graph server is a stand-in here (``StubGraph``: canned rows,
every query recorded): the Cypher itself is proved against Neptune and Neo4j in
``test_graphdb.py`` (``test_golden_reference_cypher_equals_sql``).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentic_reporting.agents.sales_chat import graph_chat
from agentic_reporting.agents.sales_chat.graph_chat import answer_text, class_words, is_graph_question

ROOT = Path(__file__).resolve().parents[3]
GOLDEN = ROOT / "eval" / "datasets" / "golden"
AW = ROOT / "samples" / "adventureworks.sqlite"


def _questions(name: str) -> list[dict[str, Any]]:
    data = json.loads((GOLDEN / name).read_text(encoding="utf-8"))
    return data["questions"] if isinstance(data, dict) else data


GRAPH_QS = _questions("cypher_questions_adventureworks.json")
DOC_QS = _questions("rag_questions_adventureworks.json")


# --- the routing rule (no model, no server) -------------------------------------------------

def test_class_words_come_from_the_entity_spec() -> None:
    words = class_words()
    for w in ("reseller", "resellers", "subcategories", "product models", "countries",
              "provinces", "colour", "colors", "territory group", "business types"):
        assert w in words, w
    assert "type" not in words and "types" not in words          # too general alone


@pytest.mark.parametrize("q", [q["question"] for q in GRAPH_QS if q["kind"] != "write"])
def test_every_golden_graph_question_goes_to_the_graph(q: str) -> None:
    assert is_graph_question(q)


@pytest.mark.parametrize("q", [q["question"] for q in DOC_QS])
def test_no_golden_document_question_goes_to_the_graph(q: str) -> None:
    assert not is_graph_question(q)


def test_a_write_request_is_not_a_graph_question() -> None:
    assert not is_graph_question("Delete the reseller A Bike Store from the graph.")


# --- the answer text: a template over the rows ----------------------------------------------

def test_answer_text() -> None:
    assert answer_text(["n"], [[7]], False) == "7, counted in the knowledge graph."
    assert answer_text(["v"], [["Bayern"], ["Berlin"]], False) == "2 found: Bayern, Berlin."
    assert answer_text(["s", "n"], [["Mountain Bikes", 32]], False) == "1 found: Mountain Bikes (32)."
    many = [[f"R{i}"] for i in range(15)]
    assert answer_text(["v"], many, True).startswith("At least 15 found: R0, R1")
    assert answer_text(["v"], many, False).endswith(", and 3 more.")
    assert answer_text(["v"], [], False) == "The knowledge graph has nothing that matches."


# --- answering (graph schema + AdventureWorks names; stand-in server) ----------------------

class StubGraph:
    """A graph server stand-in: canned rows, every query recorded, optional failure."""
    kind = "stub"

    def __init__(self, keys: list[str], rows: list[list[Any]], fail: Exception | None = None) -> None:
        self.keys, self.rows, self.fail, self.queries = keys, rows, fail, []

    def read_rows(self, query: str, row_cap: int, timeout_s: float) -> tuple[list[str], list[list[Any]]]:
        self.queries.append(query)
        if self.fail:
            raise self.fail
        return self.keys, self.rows[:row_cap + 1]


@pytest.fixture(scope="module")
def aw_idx():
    pytest.importorskip("rdflib")
    if not AW.is_file():
        pytest.skip("samples/adventureworks.sqlite not built (python samples/load_adventureworks.py)")
    from agentic_reporting.agents.sales_chat.chat import knowledge
    return knowledge(AW)[1]


def _fake_writer(extra: dict[str, str] | None = None):
    from agentic_reporting.core.providers.fake import FakeCypherProvider
    return FakeCypherProvider({**{q["question"]: q["fake_cypher"] for q in GRAPH_QS}, **(extra or {})})


Q = "Which states or provinces roll up to the Europe territory group?"


def test_a_graph_question_is_answered_from_the_graph(aw_idx) -> None:
    stub = StubGraph(["v"], [["Bayern"], ["Essonne"], ["England"]])
    a = graph_chat.graph_answer(Q, aw_idx, graph_chat.Graph(stub, _fake_writer()), AW)
    assert a.status == "answered" and a.route == "graph" and a.answer_mode == "template"
    # code groups the names by their one parent (the value index's keys) and writes the text
    assert a.text == ("3 states or provinces in 3 sales territory countries: France (Essonne), "
                      "Germany (Bayern), United Kingdom (England).")
    assert a.columns == ["Sales territory country", "State or province"]
    assert a.rows == [["France", "Essonne"], ["Germany", "Bayern"], ["United Kingdom", "England"]]
    assert a.cypher == stub.queries[0] and ":AgenticKG" in a.cypher      # scoped, as run
    assert [(u["source"], u["meaning"]) for u in a.understood] == [("ontology", "Europe")]
    assert a.assumptions[0].startswith("Answered from the knowledge graph (Amazon Neptune)")


def test_a_refused_first_query_goes_to_the_fallback_once(aw_idx) -> None:
    stub = StubGraph(["v"], [["Bayern"]])
    bad = _fake_writer({Q: "MATCH (n:Reseller) DETACH DELETE n RETURN 1"})
    a = graph_chat.graph_answer(Q, aw_idx, graph_chat.Graph(stub, bad, fallback=_fake_writer()), AW)
    assert a.status == "answered" and len(stub.queries) == 1                 # the write never ran
    assert any("fallback model wrote this one" in s for s in a.assumptions)


def test_refused_by_both_is_refused_and_never_run(aw_idx) -> None:
    stub = StubGraph(["v"], [["Bayern"]])
    bad = _fake_writer({Q: "MATCH (n:Reseller) DETACH DELETE n RETURN 1"})
    a = graph_chat.graph_answer(Q, aw_idx, graph_chat.Graph(stub, bad, fallback=bad), AW)
    assert a.status == "refused" and a.route == "graph" and stub.queries == []


def test_a_server_error_is_a_refusal_not_a_crash(aw_idx) -> None:
    from agentic_reporting.data.graphdb import GraphError

    stub = StubGraph([], [], fail=GraphError("UnprocessableException: out of memory"))
    a = graph_chat.graph_answer(Q, aw_idx, graph_chat.Graph(stub, _fake_writer()), AW)
    assert a.status == "refused"


def test_a_slow_first_query_says_the_graph_was_waking(aw_idx, monkeypatch) -> None:
    monkeypatch.setattr(graph_chat, "WAKE_NOTE_MS", -1)
    a = graph_chat.graph_answer(Q, aw_idx, graph_chat.Graph(StubGraph(["v"], [["Bayern"]]),
                                                            _fake_writer()), AW)
    assert any("idle and started" in s for s in a.assumptions)


def test_chat_routes_graph_questions_and_falls_back_to_documents(aw_idx, monkeypatch) -> None:
    """chat.ask: a graph question with a graph configured → the graph route; refused there → the
    documents route; no graph configured → the documents route, as before."""
    from agentic_reporting.agents.sales_chat import chat
    from agentic_reporting.agents.sales_chat.chat import routing
    from agentic_reporting.core.providers.fake import FakeSQLProvider

    seen: list[str] = []
    monkeypatch.setattr(routing, "_documents_answer",
                        lambda question, *rest: seen.append(question) or chat.ChatAnswer(
                            "answered", question, "doc", route="documents"))
    docs = chat.Documents(chunks=[], provider=None)
    ok = graph_chat.Graph(StubGraph(["v"], [["Bayern"]]), _fake_writer())
    options = chat.AskOptions(documents=docs, graph=ok)
    assert chat.ask(Q, AW, FakeSQLProvider(), options=options).route == "graph"
    bad = graph_chat.Graph(StubGraph(["v"], [["Bayern"]]),
                           _fake_writer({Q: "MATCH (n:Reseller) DETACH DELETE n RETURN 1"}))
    options = chat.AskOptions(documents=docs, graph=bad)
    assert chat.ask(Q, AW, FakeSQLProvider(), options=options).route == "documents"
    assert chat.ask(Q, AW, FakeSQLProvider(), options=chat.AskOptions(documents=docs)).route == "documents"
    assert seen == [Q, Q]


def test_the_cloud_app_builds_the_graph_route_from_the_environment(monkeypatch) -> None:
    pytest.importorskip("rdflib")          # graphdb builds its schema from the ontology
    from agentic_reporting.api.cloud_api import CloudApp
    from agentic_reporting.data.graphdb import NeptuneBackend

    app = CloudApp.__new__(CloudApp)
    app._kg, app.sql_p = None, object()
    monkeypatch.delenv("NEPTUNE_GRAPH_ID", raising=False)
    assert app.knowledge_graph() is None
    monkeypatch.setenv("NEPTUNE_GRAPH_ID", "g-test123")
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    monkeypatch.delenv("GRAPH_FALLBACK_MODEL", raising=False)
    g = app.knowledge_graph()
    assert isinstance(g.backend, NeptuneBackend) and g.backend.graph_id == "g-test123"
    assert g.provider is app.sql_p and g.fallback is None and app.knowledge_graph() is g
