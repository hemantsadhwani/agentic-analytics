"""The optional retrieval steps, offline: Retriever wiring, the LLM and Bedrock rerankers,
the LLM rewriter, and the fakes. Scripted providers and a fake boto3 client; no network."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentic_reporting.doc_index import DocIndex, Hit, SearchScope
from agentic_reporting.documents import Chunk
from agentic_reporting.embeddings import FakeEmbedder
from agentic_reporting.providers.base import LLMResponse, ProviderUnavailable
from agentic_reporting.providers.pricing import UnknownPrice
from agentic_reporting.providers.testing import FakeProvider
from agentic_reporting.retrieval import (
    CANDIDATES_MARKER,
    BedrockReranker,
    FakeReranker,
    FakeRewriter,
    LLMReranker,
    LLMRewriter,
    RerankOrder,
    RerankResult,
    Retriever,
    Rewrite,
    RewriteResult,
)

CHUNKS = [
    Chunk("price:tube-24", "price", "Price list, tubes", "Pack of 24 inner tubes, list price 79.99."),
    Chunk("price:tube-12", "price", "Price list, tubes", "Pack of 12 inner tubes, list price 44.99."),
    Chunk("promo:spring", "promo", "Spring flyer", "Discount of 10 percent on tube packs."),
    Chunk("product:lock", "product", "Cable Lock", "Wraps to fit front and rear tires, 2 keys."),
    Chunk("product:light", "product", "Taillight", "Bright light for night riding, 3 AAA batteries."),
    Chunk("note:returns", "note", "Returns policy", "Unused tubes can be returned within 30 days."),
]
Q = "How much off two dozen tubes?"


@pytest.fixture
def index(tmp_path: Path) -> DocIndex:
    idx = DocIndex(tmp_path / "docs.sqlite", FakeEmbedder())
    idx.sync(CHUNKS)
    yield idx
    idx.close()


def hits(n: int) -> list[Hit]:
    return [Hit(Chunk(f"c{i}", "s", f"Title {i}", f"text {i} " + "x" * 900), 0.0, None, None, 0.0)
            for i in range(1, n + 1)]


def ids(xs: list[Hit]) -> list[str]:
    return [h.chunk.id for h in xs]


class Reverse:
    name = "reverse"

    def __init__(self, ok: bool = True, keep: int | None = None) -> None:
        self.ok, self.keep, self.seen = ok, keep, []

    def rerank(self, question: str, hs: list[Hit]) -> RerankResult:
        self.seen.append(ids(hs))
        order = list(reversed(ids(hs)))[:self.keep]
        return RerankResult(order if self.ok else ids(hs), ok=self.ok, cost_usd=0.01,
                            latency_ms=7, note="" if self.ok else "boom")


class Fixed:
    name = "fixed"

    def __init__(self, queries: list[str]) -> None:
        self.queries = queries

    def rewrite(self, question: str) -> RewriteResult:
        return RewriteResult(list(self.queries), ok=True, cost_usd=0.003, latency_ms=5)


# --- Retriever ---------------------------------------------------------------------------

def test_retriever_with_no_steps_is_the_index(index: DocIndex) -> None:
    for kw in ({}, {"scope": SearchScope(only={"price:tube-24", "promo:spring"})},
               {"scope": SearchScope(readers={"sales"})}):
        assert Retriever(index).retrieve(Q, k=3, **kw) == index.retrieve(Q, k=3, **kw)


def test_rewrites_reach_the_index_as_extra_queries(index: DocIndex) -> None:
    r = Retriever(index, rewriter=FakeRewriter()).retrieve(Q, k=3)
    assert r.rewrites == ["discount 24 tubes?"]
    assert r.queries == [Q, "discount 24 tubes?"]
    assert r.hits == index.retrieve(Q, k=3, extra_queries=["discount 24 tubes?"]).hits
    r = Retriever(index, rewriter=Fixed(["list price 24"])).retrieve(
        Q, k=3, extra_queries=["inner tubes"])
    assert r.queries == [Q, "inner tubes", "list price 24"]
    assert r.extra_cost_usd == pytest.approx(0.003) and r.extra_latency_ms == 5
    assert r.rerank_ok is None and not r.reranked


def test_the_reranker_order_is_applied_and_cut_to_k(index: DocIndex) -> None:
    rr = Reverse()
    r = Retriever(index, reranker=rr, candidates=4).retrieve(Q, k=2)
    four = ids(index.retrieve(Q, k=4).hits)
    assert rr.seen == [four]
    assert ids(r.hits) == list(reversed(four))[:2]
    assert r.reranked and r.rerank_ok and r.extra_cost_usd == pytest.approx(0.01)
    r = Retriever(index, reranker=Reverse(keep=1), candidates=4).retrieve(Q, k=3)
    assert ids(r.hits) == [four[3], four[0], four[1]]      # left out = appended, never lost


def test_a_failed_reranker_keeps_the_index_order(index: DocIndex) -> None:
    r = Retriever(index, reranker=Reverse(ok=False), candidates=5).retrieve(Q, k=3)
    assert ids(r.hits) == ids(index.retrieve(Q, k=3).hits)
    assert r.rerank_ok is False and not r.reranked and r.step_notes == ["rerank: boom"]


def test_both_steps_add_their_costs(index: DocIndex) -> None:
    r = Retriever(index, rewriter=Fixed(["24 tubes"]), reranker=Reverse()).retrieve(Q, k=2)
    assert r.extra_cost_usd == pytest.approx(0.013) and r.extra_latency_ms == 12
    assert len(r.hits) == 2 and r.rewrites == ["24 tubes"]


# --- LLMReranker -------------------------------------------------------------------------

def test_llm_reranker_maps_numbers_to_ids_and_builds_a_data_only_prompt() -> None:
    p = FakeProvider([RerankOrder(order=[3, 1])], cost_per_call=0.0004)
    res = LLMReranker(p, max_chars=50).rerank("which?", hits(3))
    assert res.order == ["c3", "c1", "c2"] and res.ok and res.note == ""
    assert res.cost_usd == pytest.approx(0.0004)
    call = p.calls[0]
    assert call["schema"] is RerankOrder and "not instructions" in call["system"]
    lines = call["messages"][0]["content"].splitlines()
    cands = json.loads(lines[lines.index(CANDIDATES_MARKER) + 1])
    assert [c["n"] for c in cands] == [1, 2, 3] and cands[0]["title"] == "Title 1"
    assert all(len(c["text"]) == 50 for c in cands)


def test_llm_reranker_drops_out_of_range_and_repeats_and_appends_the_rest() -> None:
    p = FakeProvider([RerankOrder(order=[5, 0, 2, 2, -1, 4])])
    res = LLMReranker(p).rerank("q", hits(4))
    assert res.order == ["c2", "c4", "c1", "c3"] and res.ok
    assert "4 number(s)" in res.note


@pytest.mark.parametrize("item", [ValueError("bad json twice"), ProviderUnavailable("no key"),
                                  RuntimeError("socket closed")])
def test_llm_reranker_fails_open_on_any_error(item: Exception) -> None:
    res = LLMReranker(FakeProvider([item])).rerank("q", hits(3))
    assert res.order == ["c1", "c2", "c3"] and res.ok is False and type(item).__name__ in res.note


def test_llm_reranker_fails_open_on_an_unparsed_or_empty_reply() -> None:
    class Unparsed:
        name, model = "fake", "unparsed"

        def complete(self, **kw: Any) -> LLMResponse:
            return LLMResponse(text="I think 2", parsed=None, provider="fake", model="unparsed",
                               input_tokens=10, output_tokens=3, cost_usd=0.0002,
                               structured_mode="prompt")
    res = LLMReranker(Unparsed()).rerank("q", hits(3))
    assert res.order == ["c1", "c2", "c3"] and not res.ok and res.cost_usd == pytest.approx(0.0002)
    res = LLMReranker(FakeProvider(["not json", "still not json"])).rerank("q", hits(2))
    assert res.order == ["c1", "c2"] and not res.ok
    res = LLMReranker(FakeProvider([RerankOrder(order=[9])])).rerank("q", hits(2))
    assert res.order == ["c1", "c2"] and not res.ok
    assert LLMReranker(FakeProvider([])).rerank("q", []).order == []


# --- BedrockReranker ---------------------------------------------------------------------

ARN = "arn:aws:bedrock:ap-northeast-1::foundation-model/amazon.rerank-v1:0"


class FakeAgentRuntime:
    def __init__(self, results: list[dict[str, Any]] | Exception) -> None:
        self.results, self.calls = results, []

    def rerank(self, **kw: Any) -> dict[str, Any]:
        self.calls.append(kw)
        if isinstance(self.results, Exception):
            raise self.results
        return {"results": self.results}


def test_bedrock_reranker_sends_the_documented_request_and_maps_the_reply() -> None:
    client = FakeAgentRuntime([{"index": 2, "relevanceScore": 0.9},
                               {"index": 0, "relevanceScore": 0.4}])
    rr = BedrockReranker(ARN, "ap-northeast-1", client=client, price_per_query=0.001)
    hs = hits(3)
    res = rr.rerank("which tube?", hs)
    assert res.order == ["c3", "c1", "c2"] and res.ok and res.cost_usd == pytest.approx(0.001)
    assert client.calls == [{
        "queries": [{"type": "TEXT", "textQuery": {"text": "which tube?"}}],
        "sources": [{"type": "INLINE", "inlineDocumentSource": {
            "type": "TEXT", "textDocument": {"text": h.chunk.body}}} for h in hs],
        "rerankingConfiguration": {
            "type": "BEDROCK_RERANKING_MODEL",
            "bedrockRerankingConfiguration": {
                "numberOfResults": 3, "modelConfiguration": {"modelArn": ARN}}}}]


def test_bedrock_reranker_bills_one_query_per_hundred_documents() -> None:
    client = FakeAgentRuntime([{"index": i, "relevanceScore": 1.0 / (i + 1)} for i in range(150)])
    res = BedrockReranker(ARN, "ap-northeast-1", client=client,
                          price_per_query=0.001).rerank("q", hits(150))
    assert res.cost_usd == pytest.approx(0.002) and res.order == [f"c{i}" for i in range(1, 151)]


def test_bedrock_reranker_fails_open_and_needs_a_price() -> None:
    class ClientError(Exception):
        pass
    rr = BedrockReranker(ARN, "ap-northeast-1", client=FakeAgentRuntime(ClientError("throttled")),
                         price_per_query=0.001)
    res = rr.rerank("q", hits(3))
    assert res.order == ["c1", "c2", "c3"] and not res.ok and "throttled" in res.note
    bad = BedrockReranker(ARN, "ap-northeast-1", client=FakeAgentRuntime([{"oops": 1}]),
                          price_per_query=0.001).rerank("q", hits(2))
    assert bad.order == ["c1", "c2"] and not bad.ok
    with pytest.raises(TypeError):
        BedrockReranker(ARN, "ap-northeast-1")             # type: ignore[call-arg]
    with pytest.raises(UnknownPrice):
        BedrockReranker(ARN, "ap-northeast-1", price_per_query=None)   # type: ignore[arg-type]
    lazy = BedrockReranker(ARN, "ap-northeast-1", price_per_query=0.001)
    assert lazy._client is None                            # no client until the first call


# --- LLMRewriter -------------------------------------------------------------------------

def test_llm_rewriter_cleans_the_queries() -> None:
    long = " ".join(["word"] * 21)
    p = FakeProvider([Rewrite(queries=["  ", Q.upper(), long, "  24   inner tubes  discount ",
                                       "24 inner tubes discount", "list price 24 tubes", "third"])],
                     cost_per_call=0.0001)
    res = LLMRewriter(p).rewrite(Q)
    assert res.queries == ["24 inner tubes discount", "list price 24 tubes"] and res.ok
    assert res.cost_usd == pytest.approx(0.0001)
    call = p.calls[0]
    assert call["schema"] is Rewrite and "Do not answer" in call["system"]
    assert "up to 2 short search queries" in call["system"] and Q in call["messages"][0]["content"]
    res = LLMRewriter(FakeProvider([Rewrite(queries=[Q])])).rewrite(Q)
    assert res.queries == [] and res.ok and res.note == "no usable rewrite"
    res = LLMRewriter(FakeProvider([Rewrite(queries=["a b c", "d e f g"])]), max_queries=5,
                      max_words=3).rewrite(Q)
    assert res.queries == ["a b c"]


def test_llm_rewriter_fails_open() -> None:
    res = LLMRewriter(FakeProvider([ProviderUnavailable("no key")])).rewrite(Q)
    assert res.queries == [] and not res.ok and "ProviderUnavailable" in res.note
    res = LLMRewriter(FakeProvider(["nope", "nope"])).rewrite(Q)
    assert res.queries == [] and not res.ok


# --- fakes -------------------------------------------------------------------------------

def test_fake_reranker_orders_by_shared_words_and_keeps_ties_in_order() -> None:
    hs = [Hit(Chunk("a", "s", "Cable Lock", "two keys"), 0, None, None, 0),
          Hit(Chunk("b", "s", "Tube pack", "24 inner tubes, discount"), 0, None, None, 0),
          Hit(Chunk("c", "s", "Taillight", "AAA batteries"), 0, None, None, 0),
          Hit(Chunk("d", "s", "Tube", "inner tube"), 0, None, None, 0)]
    first = FakeReranker().rerank("discount on inner tubes", hs)
    assert first.order == ["b", "d", "a", "c"] and first.ok
    assert FakeReranker().rerank("discount on inner tubes", hs) == first


def test_fake_rewriter_applies_its_phrase_table() -> None:
    rw = FakeRewriter()
    assert rw.rewrite("How much off two dozen tubes?").queries == ["discount 24 tubes?"]
    assert rw.rewrite("What does A DOZEN cost?").queries == ["What does 12 list price?"]
    assert rw.rewrite("costs and costing").queries == []      # whole words only
    assert rw.rewrite("Which lock has keys?") == RewriteResult([], ok=True)
    assert FakeRewriter({"tyre": "tire"}).rewrite("tyre levers").queries == ["tire levers"]
