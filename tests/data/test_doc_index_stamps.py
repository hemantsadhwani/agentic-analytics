"""The index with stamps: stamps rewrite without embedding, readers filter
before ranking, mentions widen the entity filter, extra queries add fusion lists. Offline."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from agentic_reporting.data.doc_index import DocIndex, Retrieval, SearchScope, memory_index
from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.embeddings import FakeEmbedder

MODEL = "DimProduct.ModelName"
SUB = "DimProductSubcategory.EnglishProductSubcategoryName"

class Counting:
    """FakeEmbedder that records every call (and charges $0.001 per text, so costs show)."""

    model_id, dim = FakeEmbedder.model_id, FakeEmbedder.dim

    def __init__(self) -> None:
        self.inner = FakeEmbedder()
        self.calls: list[tuple[str, list[str]]] = []
        self.tokens, self.cost_usd = 0, 0.0
        self._lock = threading.Lock()

    def embed(self, texts: list[str], kind: str) -> list[list[float]]:
        return self.embed_with_cost(texts, kind)[0]

    def embed_with_cost(self, texts: list[str], kind: str) -> tuple[list[list[float]], float]:
        with self._lock:
            self.calls.append((kind, list(texts)))
            self.cost_usd += 0.001 * len(texts)
        return self.inner.embed(texts, kind), 0.001 * len(texts)


class NoPerCallCost:
    """An embedder without ``embed_with_cost``: the index diffs its running total."""

    model_id, dim = FakeEmbedder.model_id, FakeEmbedder.dim

    def __init__(self) -> None:
        self.inner = FakeEmbedder()
        self.tokens, self.cost_usd = 0, 0.0

    def embed(self, texts: list[str], kind: str) -> list[list[float]]:
        self.cost_usd += 0.002 * len(texts)
        return self.inner.embed(texts, kind)


def product(cid: str, name: str, sub: str, text: str, **meta: Any) -> Chunk:
    return Chunk(f"product:{cid}", "product", f"Product model {name} ({sub}, Bikes)", text,
                 {MODEL: name, SUB: sub}, dict(meta))


BASE = [
    product("road-150", "Road-150", "Road Bikes", "Top competition bike, ridden by race winners."),
    product("mountain-200", "Mountain-200", "Mountain Bikes", "Back-country riding with 28 gears."),
    product("taillight", "Taillight", "Lights", "Bright light for night riding; 3 AAA batteries."),
]


def open_index(chunks: list[Chunk], emb: Any = None) -> DocIndex:
    idx = memory_index(emb or FakeEmbedder())
    idx.sync(chunks)
    return idx


def ids(r: Retrieval) -> list[str]:
    return [h.chunk.id for h in r.hits]


# --- restamp -----------------------------------------------------------------------------

def test_a_changed_stamp_is_rewritten_in_place_without_embedding() -> None:
    emb = Counting()
    idx = open_index(BASE, emb)
    assert len(emb.calls) == 1                         # the first build: one batch
    before = idx._vectors([c.id for c in BASE])
    changed = [product("road-150", "Road-150", "Road Bikes",
                       "Top competition bike, ridden by race winners.", page=3,
                       readers=["sales"]),
               Chunk(BASE[1].id, BASE[1].source, BASE[1].title, BASE[1].text,
                     {MODEL: "Mountain-200"}),          # one entity fewer
               BASE[2]]
    stats = idx.sync(changed)
    assert stats == {**stats, "added": 0, "updated": 0, "deleted": 0, "restamped": 2,
                     "unchanged": 1, "embed_tokens": 0, "embed_cost_usd": 0.0}
    assert len(emb.calls) == 1                         # no embedding call at all
    after = {c.id: c for c in idx.chunks()}
    assert after["product:road-150"].meta == {"page": 3, "readers": ["sales"]}
    assert after["product:mountain-200"].entities == {MODEL: "Mountain-200"}
    assert idx._vectors(list(before)) == before
    again = idx.sync(changed)
    assert again["restamped"] == 0 and again["unchanged"] == 3
    text_change = [*changed[:2], Chunk(BASE[2].id, BASE[2].source, BASE[2].title,
                                       "Now with 4 AAA batteries.", BASE[2].entities)]
    moved = idx.sync(text_change)
    assert moved["updated"] == 1 and moved["restamped"] == 0 and len(emb.calls) == 2


def test_stamp_order_does_not_count_as_a_change() -> None:
    a = product("x", "X-1", "Locks", "A lock.", kind="pdf", page=1)
    idx = open_index([a])
    b = Chunk(a.id, a.source, a.title, a.text, a.entities, {"page": 1, "kind": "pdf"})
    assert idx.sync([b])["unchanged"] == 1


# --- readers -----------------------------------------------------------------------------

READ = [
    product("open", "Open-1", "Locks", "Cable lock with two keys."),
    product("public", "Public-1", "Locks", "Cable lock for everyone, two keys.", readers=["all"]),
    product("finance", "Finance-1", "Locks", "Cable lock price list, two keys.",
            readers=["finance"]),
    product("hr", "Hr-1", "Locks", "Cable lock staff note, two keys.", readers=["hr", "admin"]),
]
Q_LOCK = "cable lock keys"


@pytest.mark.parametrize("readers,want", [
    (None, {"open", "public"}),                     # no group: open and "all" only
    (set(), {"open", "public"}),
    ({"finance"}, {"open", "public", "finance"}),
    ({"admin"}, {"open", "public", "hr"}),
    ({"finance", "hr"}, {"open", "public", "finance", "hr"}),
    ({"legal"}, {"open", "public"}),                # a group nobody stamped
])
def test_readers_decide_which_chunks_are_seen(readers: set[str] | None,
                                              want: set[str]) -> None:
    idx = open_index(READ)
    r = idx.retrieve(Q_LOCK, k=10, scope=SearchScope(readers=readers))
    assert {cid.split(":")[1] for cid in ids(r)} == want


def test_the_reader_filter_runs_before_ranking_on_both_lists() -> None:
    secret = product("secret", "Secret-1", "Locks", "Cable lock keys.", readers=["board"])
    idx = open_index([*READ, secret])
    seen = idx.retrieve("cable lock keys", k=10, scope=SearchScope(readers={"board"}))
    top = seen.hits[0]
    assert top.chunk.id == "product:secret"        # unfiltered, it wins both lists
    assert top.keyword_rank == 1 and top.vector_rank == 1
    hidden = idx.retrieve("cable lock keys", k=10, scope=SearchScope(readers={"finance"}))
    assert "product:secret" not in ids(hidden)
    # Filtered after ranking, the best visible chunk would hold rank 2 in each list.
    assert min(h.keyword_rank for h in hidden.hits if h.keyword_rank) == 1
    assert min(h.vector_rank for h in hidden.hits if h.vector_rank) == 1
    assert hidden.keyword_hits == len(hidden.hits) == 3


def test_readers_that_leave_nothing_give_nothing() -> None:
    idx = open_index(READ[2:])              # finance and hr chunks only
    r = idx.retrieve(Q_LOCK, k=5, scope=SearchScope(readers={"legal"}))
    assert r.hits == [] and r.keyword_hits == 0
    assert not r.filter_dropped                        # never dropped like the entity filter
    assert ids(idx.retrieve(Q_LOCK, k=5)) == []        # no group at all: closed by default


def test_readers_compose_with_entities_and_only() -> None:
    idx = open_index(READ)
    r = idx.retrieve(Q_LOCK, k=10, scope=SearchScope(entities={MODEL: ["Finance-1", "Hr-1"]},
                                                     readers={"finance"}))
    assert ids(r) == ["product:finance"] and r.filtered_by == {MODEL: ["Finance-1", "Hr-1"]}
    # The entities name only a hidden chunk: the entity filter is dropped, readers stay.
    r = idx.retrieve(Q_LOCK, k=10, scope=SearchScope(entities={MODEL: ["Hr-1"]}, readers={"finance"}))
    assert r.filter_dropped and set(ids(r)) == {"product:open", "product:public",
                                                "product:finance"}
    r = idx.retrieve(Q_LOCK, k=10, scope=SearchScope(only={"product:hr", "product:open"},
                                                     readers={"finance"}))
    assert ids(r) == ["product:open"]
    r = idx.retrieve(Q_LOCK, k=10, scope=SearchScope(only={"product:hr"}, readers={"finance"}))
    assert r.hits == [] and r.keyword_hits == 0
    r = idx.retrieve(Q_LOCK, k=10, scope=SearchScope(only={"product:hr", "product:open"},
                                                     entities={MODEL: ["Hr-1"]},
                                                     readers={"finance"}))
    assert r.hits == []                                 # ``only`` stays strict, as before


# --- mentions ----------------------------------------------------------------------------

def test_mentions_let_the_entity_filter_find_a_chunk_that_names_a_product() -> None:
    flyer = Chunk("pdf:flyer:p1", "pdf", "Spring flyer, page 1",
                  "Mountain-200 and Road-150: 10 percent off this month.", {},
                  {"mentions": {MODEL: ["Mountain-200", "Road-150"]}})
    idx = open_index([*BASE, flyer])
    r = idx.retrieve("discount this month", k=10, scope=SearchScope(entities={MODEL: ["Mountain-200"]}))
    assert set(ids(r)) == {"product:mountain-200", "pdf:flyer:p1"} and not r.filter_dropped
    r = idx.retrieve("discount this month", k=10, scope=SearchScope(entities={MODEL: ["Taillight"]}))
    assert ids(r) == ["product:taillight"]


# --- extra queries -----------------------------------------------------------------------

def test_extra_queries_add_lists_and_never_remove_the_questions_own() -> None:
    emb = Counting()
    idx = open_index(BASE, emb)
    q = "which bike do race winners ride"
    plain = idx.retrieve(q, k=10)
    more = idx.retrieve(q, k=10, extra_queries=["night batteries AAA", q.upper(), "  ", None])
    assert more.queries == [q, "night batteries AAA"]   # repeats of the question dropped
    p, m = ({h.chunk.id: h for h in r.hits} for r in (plain, more))
    assert set(p) <= set(m)
    for cid, h in p.items():                            # lists only add to a score
        assert m[cid].score >= h.score
        assert (m[cid].keyword_rank, m[cid].vector_rank, m[cid].cosine) == (
            h.keyword_rank, h.vector_rank, h.cosine)    # ranks describe the question
    assert m["product:taillight"].score > p["product:taillight"].score
    assert (more.keyword_hits, more.max_cosine) == (plain.keyword_hits, plain.max_cosine)
    assert more.embed_cost_usd == pytest.approx(0.002)   # both queries, one call
    assert emb.calls[-1] == ("query", [q, "night batteries AAA"])


def test_embed_cost_covers_every_query_without_a_per_call_cost() -> None:
    idx = open_index(BASE, NoPerCallCost())
    r = idx.retrieve("race bike", k=2, extra_queries=["gears", "lights"])
    assert r.embed_cost_usd == pytest.approx(0.006)
    assert idx.retrieve("race bike", k=2).embed_cost_usd == pytest.approx(0.002)


def test_old_retrieval_constructions_still_work() -> None:
    r = Retrieval([], 0, 0.0)
    assert (r.queries, r.rewrites, r.reranked, r.rerank_ok, r.extra_cost_usd,
            r.extra_latency_ms) == ([], [], False, None, 0.0, 0)
    assert Chunk("a", "s", "t", "x").meta == {}
    assert Chunk("a", "s", "t", "x").hash == Chunk("a", "s", "t", "x", {}, {"page": 9}).hash


# --- threads -----------------------------------------------------------------------------

def test_many_threads_retrieve_with_readers_and_extra_queries() -> None:
    idx = open_index([*BASE, *READ])
    cases = [(Q_LOCK, {"finance"}, None), (Q_LOCK, None, ["two keys"]),
             ("race winners", {"hr"}, ["competition"]), ("night batteries", None, None),
             (Q_LOCK, {"admin", "finance"}, ["price list"]), ("gears", {"legal"}, ["28"])]
    want = [ids(idx.retrieve(q, k=4, scope=SearchScope(readers=rd), extra_queries=ex))
            for q, rd, ex in cases]
    gate = threading.Barrier(len(cases))

    def run(case: tuple[str, set[str] | None, list[str] | None]) -> list[str]:
        gate.wait()
        q, rd, ex = case
        return ids(idx.retrieve(q, k=4, scope=SearchScope(readers=rd), extra_queries=ex))
    with ThreadPoolExecutor(max_workers=len(cases)) as pool:
        got = list(pool.map(run, cases))
    assert got == want
