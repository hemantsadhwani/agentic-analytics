"""One contract for the document index (ADR-0041), on both clients: the stand-in in memory, and the real
Amazon S3 Vectors.

The offline tests stand on ``MemoryVectors``, so it must behave as the service does: the same tests run on
both. The service runs only when ``TEST_VECTOR_BUCKET`` names a vector bucket made for tests; every test
makes its own index there and deletes it.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from agentic_reporting.data.doc_index import CATALOGUE, SETTINGS, DocIndex, index_name, open_index
from agentic_reporting.data.doc_search import Found, Retrieval, SearchScope
from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.embeddings import FakeEmbedder
from agentic_reporting.data.vectors_memory import MemoryVectors

MODEL = "DimProduct.ModelName"
QUESTION = "cable lock keys"
Opener = Callable[..., DocIndex]


class OtherModel(FakeEmbedder):
    model_id = "fake-other"


def product(key: str, model: str, text: str, **meta: Any) -> Chunk:
    return Chunk(f"product:{key}", "product", f"Product model {model}", text, {MODEL: model}, meta)


BIKES = [
    product("mountain-200", "Mountain-200", "Serious back-country riding. 28 gears."),
    product("road-150", "Road-150", "Top competition bike, ridden by race winners."),
    product("taillight", "Taillight", "Affordable light for safe night riding. Uses 3 AAA batteries."),
]
LOCKS = [
    product("open", "Open-1", "Cable lock with two keys."),
    product("public", "Public-1", "Cable lock for everyone, two keys.", readers=["all"]),
    product("finance", "Finance-1", "Cable lock price list, two keys.", readers=["finance"]),
    product("hr", "Hr-1", "Cable lock staff note, two keys.", readers=["hr", "admin"]),
]


def uploaded(number: int, text: str = "a flyer row about zorbulax racks", **meta: Any) -> Chunk:
    return Chunk(f"doc:flyer:{number}", "doc", f"Flyer row {number}", text, {}, {"page": 1, **meta})


class InMemory:
    """One stand-in client per index name, as a bucket holds one index per name."""

    bucket = "memory"

    def __init__(self) -> None:
        self.clients: dict[str, MemoryVectors] = {}

    def client(self, name: str, dim: int) -> Any:
        return self.clients.setdefault(name, MemoryVectors())

    def clean(self) -> None:
        self.clients.clear()


class OnAws:
    """The real service: an index is made when a test first opens it, and deleted after the test."""

    def __init__(self, bucket: str) -> None:
        from agentic_reporting.core.aws_clients import s3_vectors
        self.bucket, self.aws, self.made = bucket, s3_vectors(), set()

    def client(self, name: str, dim: int) -> Any:
        if name not in self.made:
            self.aws.create_index(vectorBucketName=self.bucket, indexName=name, dimension=dim, **SETTINGS)
            self.made.add(name)
        return self.aws

    def clean(self) -> None:
        for name in self.made:
            self.aws.delete_index(vectorBucketName=self.bucket, indexName=name)


@pytest.fixture(params=["memory", "aws"])
def opener(request: pytest.FixtureRequest) -> Iterator[Opener]:
    """Opens this test's index; calling it again opens the same index a second time."""
    bucket = os.environ.get("TEST_VECTOR_BUCKET")
    if request.param == "aws" and not bucket:
        pytest.skip("TEST_VECTOR_BUCKET is not set: no vector bucket for tests")
    place: Any = OnAws(bucket) if request.param == "aws" else InMemory()
    test = f"t{uuid.uuid4().hex[:12]}"

    def open_it(embedder: Any = None) -> DocIndex:
        embedder = embedder or FakeEmbedder()
        name = index_name(test, embedder)
        return DocIndex(place.client(name, embedder.dim), place.bucket, name, embedder)
    yield open_it
    place.clean()


def names(found: list[Found]) -> list[str]:
    return [hit.chunk.id for hit in found]


def ids(found: Retrieval) -> list[str]:
    return [hit.chunk.id for hit in found.hits]


# --- keeping the index in step -----------------------------------------------------------

def test_sync_adds_changes_and_deletes_and_pays_only_for_changed_text(opener: Opener) -> None:
    index = opener()
    first = index.sync(BIKES)
    assert first["added"] == 3 and first["embed_tokens"] > 0
    again = index.sync(BIKES)
    assert again["unchanged"] == 3 and again["embed_tokens"] == 0
    after = index.sync([BIKES[0], product("taillight", "Taillight", "Uses 2 AA cells.")])
    assert (after["added"], after["updated"], after["deleted"], after["unchanged"]) == (0, 1, 1, 1)
    assert {chunk.id for chunk in index.chunks()} == {"product:mountain-200", "product:taillight"}
    assert index.keyword("race winners") == []                  # a deleted chunk is not searchable
    assert index.keyword("batteries") == []                     # nor is replaced text


def test_a_changed_stamp_is_rewritten_without_embedding(opener: Opener) -> None:
    index = opener()
    index.sync(BIKES)
    stamped = product("road-150", "Road-150", BIKES[1].text, page=3, readers=["sales"])
    stats = index.sync([BIKES[0], stamped, BIKES[2]])
    assert (stats["restamped"], stats["unchanged"], stats["embed_tokens"]) == (1, 2, 0)
    assert {c.id: c.meta for c in index.chunks()}["product:road-150"] == {"page": 3, "readers": ["sales"]}


def test_a_chunk_comes_back_exactly_as_it_was_stored(opener: Opener) -> None:
    chunk = Chunk("note:1", "note", 'Größe "quoted"', "Preis 1.376,99 € 日本 100%\nsecond line",
                  {MODEL: "O'Neil; DROP TABLE x"}, {"page": 2, "share": 0.25, "readers": ["all"]})
    index = opener()
    index.sync([chunk])
    assert index.chunks() == [chunk]
    scope = SearchScope(entities={MODEL: ["O'Neil; DROP TABLE x"]})
    assert ids(index.retrieve("Preis", scope=scope)) == ["note:1"]


def test_another_embedding_model_starts_with_an_empty_index(opener: Opener) -> None:
    opener().sync(BIKES)
    other = opener(OtherModel())
    assert other.chunks() == []                                 # vectors of two models never mix
    assert other.sync(BIKES)["added"] == 3


def test_a_second_opening_finds_the_same_rows(opener: Opener) -> None:
    opener().sync(BIKES)
    second = opener()
    assert second.sync(BIKES)["unchanged"] == 3
    assert ids(second.retrieve("Which light uses AAA batteries?", k=1)) == ["product:taillight"]


# --- searching ---------------------------------------------------------------------------

def test_an_exact_product_name_with_a_hyphen_is_found_by_keyword(opener: Opener) -> None:
    index = opener()
    index.sync(BIKES)
    assert names(index.keyword("mountain-200"))[0] == "product:mountain-200"
    assert names(index.keyword("Tell me about the Road-150"))[0] == "product:road-150"
    assert names(index.keyword("the 200")) == ["product:mountain-200"]        # the number alone, not "-200"


def test_words_match_by_their_stem_and_questions_are_never_operators(opener: Opener) -> None:
    index = opener()
    index.sync(BIKES)
    assert names(index.keyword("winner competitions")) == ["product:road-150"]
    for text in ("", "the of", "AND OR NOT !", "a & b | (c", "'; DROP TABLE chunks; --"):
        assert isinstance(index.keyword(text), list)
    assert len(index.chunks()) == 3


def test_both_searches_rank_the_right_chunk_first(opener: Opener) -> None:
    index = opener()
    index.sync(BIKES)
    top = index.retrieve("Which light uses AAA batteries?", k=2).hits[0]
    assert (top.chunk.id, top.keyword_rank, top.vector_rank) == ("product:taillight", 1, 1)
    assert 0 < top.cosine <= 1


def test_the_cosine_is_the_true_cosine(opener: Opener) -> None:
    index = opener()
    index.sync(BIKES)
    embedder = FakeEmbedder()
    question = embedder.embed(["night riding light"], kind="query")[0]
    want = {}
    for chunk, vector in zip(BIKES, embedder.embed([c.body for c in BIKES], kind="document"), strict=True):
        want[chunk.id] = sum(a * b for a, b in zip(question, vector, strict=True))
    got = {hit.chunk.id: hit.cosine for hit in index.vector(question)}
    assert got == pytest.approx(want, abs=1e-3)      # the service's own distance is rounded


def test_extra_queries_add_lists_and_keep_the_questions_own_ranks(opener: Opener) -> None:
    index = opener()
    index.sync(BIKES)
    plain = index.retrieve("race winners", k=10)
    more = index.retrieve("race winners", k=10, extra_queries=["night batteries AAA", "RACE WINNERS", " "])
    assert more.queries == ["race winners", "night batteries AAA"]
    ranks = {hit.chunk.id: (hit.keyword_rank, hit.vector_rank) for hit in more.hits}
    assert all(ranks[hit.chunk.id] == (hit.keyword_rank, hit.vector_rank) for hit in plain.hits)


# --- filters -----------------------------------------------------------------------------

@pytest.mark.parametrize("readers,want", [
    (None, {"open", "public"}),
    (set(), {"open", "public"}),
    ({"finance"}, {"open", "public", "finance"}),
    ({"finance", "admin"}, {"open", "public", "finance", "hr"}),
    ({"legal"}, {"open", "public"}),
])
def test_a_caller_sees_only_the_chunks_stamped_for_them(opener: Opener, readers: set[str] | None,
                                                        want: set[str]) -> None:
    index = opener()
    index.sync(LOCKS)
    found = index.retrieve(QUESTION, k=10, scope=SearchScope(readers=readers))
    assert {chunk_id.split(":")[1] for chunk_id in ids(found)} == want


def test_an_unusual_reader_stamp_stays_closed_or_open_as_written(opener: Opener) -> None:
    index = opener()
    index.sync([product("nobody", "Nobody-1", "Cable lock keys.", readers=[]),
                product("one", "One-1", "Cable lock keys.", readers="finance"),
                product("null", "Null-1", "Cable lock keys.", readers=None)])
    assert ids(index.retrieve(QUESTION)) == ["product:null"]
    finance = index.retrieve(QUESTION, scope=SearchScope(readers={"finance"}))
    assert set(ids(finance)) == {"product:null", "product:one"}


def test_a_hidden_chunk_never_takes_a_rank(opener: Opener) -> None:
    index = opener()
    index.sync([*LOCKS, product("secret", "Secret-1", "Cable lock keys.", readers=["board"])])
    hidden = index.retrieve(QUESTION, k=10, scope=SearchScope(readers={"finance"}))
    assert "product:secret" not in ids(hidden)
    assert min(hit.keyword_rank for hit in hidden.hits if hit.keyword_rank) == 1
    assert min(hit.vector_rank for hit in hidden.hits if hit.vector_rank) == 1


def test_a_named_product_narrows_the_search(opener: Opener) -> None:
    index = opener()
    flyer = uploaded(1, "Ten percent off this month.", mentions={MODEL: ["Mountain-200"]})
    index.sync([*BIKES, flyer])
    found = index.retrieve("How many gears?", k=5, scope=SearchScope(entities={MODEL: ["Mountain-200"]}))
    assert set(ids(found)) == {"product:mountain-200", "doc:flyer:1"}
    assert found.filtered_by == {MODEL: ["Mountain-200"]} and not found.filter_dropped


def test_a_text_that_names_very_many_products_is_still_indexed(opener: Opener) -> None:
    index = opener()
    named = [f"Mountain-{number}" for number in range(200, 500)]
    index.sync([*BIKES, uploaded(1, "All mountain bikes.", mentions={MODEL: named})])
    found = index.retrieve("bikes", k=5, scope=SearchScope(entities={MODEL: ["Mountain-201"]}))
    assert ids(found) == ["doc:flyer:1"]
    assert index.chunks()[0].meta["mentions"] == {MODEL: named}    # the chunk itself keeps them all


def test_a_product_filter_that_matches_nothing_is_dropped_but_readers_stay(opener: Opener) -> None:
    index = opener()
    index.sync(LOCKS)
    scope = SearchScope(entities={MODEL: ["Hr-1"]}, readers={"finance"})
    found = index.retrieve(QUESTION, k=10, scope=scope)
    assert found.filter_dropped and found.filtered_by == {}
    assert set(ids(found)) == {"product:open", "product:public", "product:finance"}


def test_only_is_strict_and_an_empty_scope_pays_nothing(opener: Opener) -> None:
    index = opener()
    index.sync(LOCKS)
    scope = SearchScope(only={"product:hr", "product:open"}, readers={"finance"})
    assert ids(index.retrieve(QUESTION, k=10, scope=scope)) == ["product:open"]
    for scope in (SearchScope(only={"product:hr"}, readers={"finance"}),
                  SearchScope(only={"product:open"}, entities={MODEL: ["Hr-1"]})):
        assert index.retrieve(QUESTION, k=10, scope=scope).hits == []
    before = index.embedder.tokens
    assert index.retrieve(QUESTION, k=10, scope=SearchScope(only=set())).hits == []
    assert index.embedder.tokens == before


# --- parts: the deploy and each uploaded document write their own -------------------------

def test_a_sync_touches_its_own_part_only(opener: Opener) -> None:
    index = opener()
    index.sync(BIKES)
    index.sync([uploaded(1)], part="doc:flyer")
    assert index.sync(BIKES)["deleted"] == 0                    # the next deploy keeps the upload
    assert index.parts() == {CATALOGUE: 3, "doc:flyer": 1}
    assert names(index.keyword("zorbulax")) == ["doc:flyer:1"]
    assert index.sync([], part="doc:flyer")["deleted"] == 1     # a removed document
    assert index.keyword("zorbulax") == [] and index.parts() == {CATALOGUE: 3}


def test_an_id_that_another_part_uses_is_refused(opener: Opener) -> None:
    index = opener()
    index.sync(BIKES)
    taken = Chunk("product:taillight", "doc", "Flyer", "takes over a product's id", meta={"readers": ["all"]})
    with pytest.raises(ValueError, match="already used"):
        index.sync([taken], part="doc:flyer")
    assert index.chunks() == sorted(BIKES, key=lambda chunk: chunk.id)


def test_a_failed_sync_leaves_the_old_rows(opener: Opener) -> None:
    class Broken(FakeEmbedder):
        def embed(self, texts: list[str], kind: str) -> list[list[float]]:
            raise RuntimeError("the model is down")

    opener().sync(BIKES)
    with pytest.raises(RuntimeError, match="the model is down"):
        opener(Broken()).sync([product("new", "New-1", "A new text.")])
    assert len(opener().chunks()) == 3


def test_more_rows_than_one_call_takes(opener: Opener) -> None:
    index = opener()
    many = [uploaded(number, f"row {number} about zorbulax racks") for number in range(1050)]
    assert index.sync(many, part="doc:flyer")["added"] == 1050
    assert index.parts() == {"doc:flyer": 1050}
    moved = [uploaded(number, f"row {number} about zorbulax racks", readers=["hr"]) for number in range(120)]
    stats = index.sync(moved, part="doc:flyer")
    assert (stats["restamped"], stats["deleted"], stats["embed_tokens"]) == (120, 930, 0)
    assert index.keyword("zorbulax") == []                      # hr only now


# --- several callers ---------------------------------------------------------------------

def test_many_threads_get_the_same_answers_as_one(opener: Opener) -> None:
    index = opener()
    index.sync([*BIKES, *LOCKS])
    questions = ["race winners", "night batteries", QUESTION, "gears"] * 3
    want = [ids(index.retrieve(q, k=4)) for q in questions]
    with ThreadPoolExecutor(max_workers=6) as pool:
        assert list(pool.map(lambda q: ids(index.retrieve(q, k=4)), questions)) == want


# --- opening the shared index -------------------------------------------------------------

def test_a_name_is_a_plain_name_and_each_model_has_its_own() -> None:
    with pytest.raises(ValueError, match="index name"):
        index_name("Docs/../x", FakeEmbedder())
    assert index_name("aw", FakeEmbedder()) != index_name("aw", OtherModel())


def test_a_real_embedder_without_a_bucket_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    class Real(FakeEmbedder):
        model_id = "amazon.some-model"

    monkeypatch.delenv("DOC_INDEX_BUCKET", raising=False)
    with pytest.raises(RuntimeError, match="DOC_INDEX_BUCKET"):
        open_index("aw", Real())
    assert open_index("aw", FakeEmbedder()).in_memory


def test_a_wrong_filter_still_shows_no_restricted_chunk(monkeypatch: pytest.MonkeyPatch) -> None:
    from agentic_reporting.data import doc_index
    index = open_index("aw", FakeEmbedder())
    index.sync(LOCKS)
    everything = {"source": {"$in": ["product"]}}
    monkeypatch.setattr(doc_index, "_filter", lambda scope: everything)
    assert set(ids(index.retrieve(QUESTION, k=10))) == {"product:open", "product:public"}


def test_a_filter_the_service_would_refuse_is_an_error_here() -> None:
    index = open_index("aw", FakeEmbedder())
    with pytest.raises(ValueError, match="at most"):
        index.retrieve(QUESTION, scope=SearchScope(only={f"product:{number}" for number in range(200)}))
