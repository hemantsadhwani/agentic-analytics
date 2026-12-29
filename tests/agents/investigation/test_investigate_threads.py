"""Parallel safety for investigations: the document index from many threads, the embedding
cost of overlapping calls, and the cache warm-up. Offline: the hashing embedder, or a stub
Bedrock client at the boundary (no network)."""

from __future__ import annotations

import io
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from agentic_reporting.agents.sales_chat import chat
from agentic_reporting.agents.sales_chat.chat import database
from agentic_reporting.agents.sales_chat.chat.documents import _documents_answer
from agentic_reporting.agents.sales_chat.rag import FakeRagProvider
from agentic_reporting.core.providers import pricing
from agentic_reporting.data.doc_index import memory_index
from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.embeddings import BedrockEmbedder, FakeEmbedder

TITAN = "amazon.titan-embed-text-v2:0"
CHUNKS = [Chunk(f"product:{i}", "product", f"Product model M-{i} (Road Bikes, Bikes)", text)
          for i, text in enumerate([
              "Top-of-the-line competition bike, ridden by race winners.",
              "Serious back-country riding with 28 gears.",
              "Bright light for night riding; uses 3 AAA batteries.",
              "Wraps to fit front and rear tires, carrier and 2 keys included.",
              "Lightweight aluminum frame for long touring days.",
              "Dissolves grease and dirt on the chain without harming the finish."])]
QUESTIONS = ["which bike do race winners ride", "how many gears for back-country riding",
             "what batteries does the light use", "how many keys come with the lock",
             "which frame is light for touring", "what does the wash dissolve"]


def test_index_built_on_one_thread_is_searched_from_six_at_once() -> None:
    index = memory_index(FakeEmbedder())
    index.sync(CHUNKS)
    want = {q: [h.chunk.id for h in index.retrieve(q, k=3).hits] for q in QUESTIONS}
    gate = threading.Barrier(len(QUESTIONS))

    def search(q: str) -> list[str]:
        gate.wait()                     # all six start together
        return [h.chunk.id for h in index.retrieve(q, k=3).hits]
    with ThreadPoolExecutor(max_workers=len(QUESTIONS)) as pool:
        got = dict(zip(QUESTIONS, pool.map(search, QUESTIONS), strict=True))
    assert got == want


class StubBedrock:
    """``invoke_model`` as Titan answers it: a vector and a token count (1,000 per word, so
    each question has its own cost). Query calls wait for each other, so they overlap."""

    def __init__(self) -> None:
        self.fake = FakeEmbedder()
        self.gate: threading.Barrier | None = None

    def invoke_model(self, **request: str) -> dict[str, Any]:
        """boto3 takes AWS's own camelCase keywords; the call must send exactly these four."""
        assert set(request) == {"modelId", "body", "contentType", "accept"}
        text = json.loads(request["body"])["inputText"]
        if self.gate is not None:
            self.gate.wait()
            time.sleep(0.02)
        out = {"embedding": self.fake._one(text), "inputTextTokenCount": 1000 * len(text.split())}
        return {"body": io.BytesIO(json.dumps(out).encode())}


def cost_of(text: str) -> float:
    return pricing.estimate_cost(TITAN, 1000 * len(text.split()), 0)


def test_overlapping_document_calls_each_get_their_own_embedding_cost() -> None:
    client = StubBedrock()
    emb = BedrockEmbedder(TITAN, client=client)
    index = memory_index(emb)
    index.sync(CHUNKS)
    docs = chat.Documents(CHUNKS, FakeRagProvider(), index, k=3)
    qs = [QUESTIONS[0], QUESTIONS[1] + " and how fast is it"]       # different lengths
    client.gate = threading.Barrier(len(qs))
    total0 = emb.cost_usd
    with ThreadPoolExecutor(max_workers=len(qs)) as pool:
        retr = list(pool.map(lambda q: index.retrieve(q, k=3), qs))
        answers = list(pool.map(lambda q: _documents_answer(q, [], docs), qs))
    for q, r, a in zip(qs, retr, answers, strict=True):
        assert r.embed_cost_usd == pytest.approx(cost_of(q))
        assert a.cost_usd == pytest.approx(cost_of(q))     # the fake RAG model costs $0
    assert cost_of(qs[0]) != cost_of(qs[1])
    assert emb.cost_usd - total0 == pytest.approx(2 * sum(cost_of(q) for q in qs))


def test_fake_embedder_reports_zero_cost_per_call() -> None:
    vecs, cost = FakeEmbedder().embed_with_cost(["a b c"], kind="query")
    assert cost == 0.0 and len(vecs) == 1


AW = Path(__file__).resolve().parents[3] / "samples" / "adventureworks.sqlite"


@pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite")
def test_warm_fills_the_lazy_caches_once() -> None:
    from agentic_reporting.agents.investigation.warm import warm
    from agentic_reporting.agents.sales_chat import graph_chat, understood

    class Provider:
        built = 0

        @property
        def client(self) -> str:
            Provider.built += 1
            return "client"

    took = warm(AW, provider=Provider())
    assert {"knowledge", "hierarchy", "graph_words", "provider_client"} <= set(took)
    assert Provider.built == 1
    key = str(AW.resolve())
    assert any(k[0] == key for k in database._CACHE)
    assert any(k[0] == key for k in understood._CACHE)
    assert graph_chat._CLASS_RE
    before = (dict(database._CACHE), dict(understood._CACHE))
    warm(AW)                                       # idempotent: nothing is rebuilt
    assert (dict(database._CACHE), dict(understood._CACHE)) == before
