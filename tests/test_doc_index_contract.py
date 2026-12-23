"""One contract, both document indexes (ADR-0040): SQLite and Postgres with pgvector.

The same tests run on each, so "the search can move to Postgres" is a tested claim. Postgres runs
only when ``TEST_POSTGRES_URL`` names a throwaway database with pgvector (CI sets one up). Every
test uses a fresh index name and drops its tables, so it never touches other rows.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from agentic_reporting.doc_index import DocIndex
from agentic_reporting.doc_search import Retrieval, SearchScope
from agentic_reporting.documents import Chunk
from agentic_reporting.embeddings import FakeEmbedder

MODEL = "DimProduct.ModelName"
QUESTION = "cable lock keys"
OpenIndex = Callable[..., Any]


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


@pytest.fixture(params=["sqlite", "postgres"])
def open_index(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[OpenIndex]:
    """Opens this test's one index; calling it again opens the same index a second time."""
    opened: list[Any] = []
    if request.param == "sqlite":
        def opener(embedder: Any = None) -> Any:
            opened.append(DocIndex(tmp_path / "docs.sqlite", embedder or FakeEmbedder()))
            return opened[-1]
    else:
        url = os.environ.get("TEST_POSTGRES_URL")
        if not url:
            pytest.skip("TEST_POSTGRES_URL is not set: no throwaway Postgres with pgvector")
        from agentic_reporting.doc_index_pg import PostgresDocIndex
        name = f"t_{uuid.uuid4().hex[:12]}"

        def opener(embedder: Any = None) -> Any:
            opened.append(PostgresDocIndex(url, name, embedder or FakeEmbedder()))
            return opened[-1]
    yield opener
    for index in opened:
        if hasattr(index, "drop"):
            index.drop()
        index.close()


def ids(found: Retrieval) -> list[str]:
    return [hit.chunk.id for hit in found.hits]


def build_file(path: Path, chunks: list[Chunk], embedder: Any = None) -> Path:
    """An index file as the upload pipeline publishes it."""
    index = DocIndex(path, embedder or FakeEmbedder())
    index.sync(chunks)
    index.close()
    return path


# --- keeping the index in step -----------------------------------------------------------

def test_sync_adds_changes_and_deletes_and_pays_only_for_changed_text(open_index: OpenIndex) -> None:
    index = open_index()
    first = index.sync(BIKES)
    assert first["added"] == 3 and first["embed_tokens"] > 0
    again = index.sync(BIKES)
    assert again["unchanged"] == 3 and again["embed_tokens"] == 0
    after = index.sync([BIKES[0], product("taillight", "Taillight", "Uses 2 AA cells.")])
    assert (after["added"], after["updated"], after["deleted"], after["unchanged"]) == (0, 1, 1, 1)
    assert {chunk.id for chunk in index.chunks()} == {"product:mountain-200", "product:taillight"}
    assert index.keyword("race winners") == []                  # a deleted chunk is not searchable
    assert index.keyword("batteries") == []                     # nor is replaced text


def test_a_changed_stamp_is_rewritten_without_embedding(open_index: OpenIndex) -> None:
    index = open_index()
    index.sync(BIKES)
    stamped = product("road-150", "Road-150", BIKES[1].text, page=3, readers=["sales"])
    stats = index.sync([BIKES[0], stamped, BIKES[2]])
    assert (stats["restamped"], stats["unchanged"], stats["embed_tokens"]) == (1, 2, 0)
    assert {c.id: c.meta for c in index.chunks()}["product:road-150"] == {"page": 3, "readers": ["sales"]}


def test_a_chunk_comes_back_exactly_as_it_was_stored(open_index: OpenIndex) -> None:
    chunk = Chunk("note:1", "note", 'Größe "quoted"', "Preis 1.376,99 € 日本 100%\nsecond line",
                  {MODEL: "O'Neil; DROP TABLE x"}, {"page": 2, "share": 0.25, "readers": ["all"]})
    index = open_index()
    index.sync([chunk])
    assert index.chunks() == [chunk]
    scope = SearchScope(entities={MODEL: ["O'Neil; DROP TABLE x"]})
    assert ids(index.retrieve("Preis", scope=scope)) == ["note:1"]


def test_another_embedding_model_starts_with_an_empty_index(open_index: OpenIndex) -> None:
    open_index().sync(BIKES)
    other = open_index(OtherModel())
    assert other.chunks() == []                                 # vectors of two models never mix
    assert other.sync(BIKES)["added"] == 3


def test_a_second_opening_finds_the_same_rows(open_index: OpenIndex) -> None:
    open_index().sync(BIKES)
    second = open_index()
    assert second.sync(BIKES)["unchanged"] == 3
    assert ids(second.retrieve("Which light uses AAA batteries?", k=1)) == ["product:taillight"]


# --- searching ---------------------------------------------------------------------------

def test_an_exact_product_name_with_a_hyphen_is_found_by_keyword(open_index: OpenIndex) -> None:
    index = open_index()
    index.sync(BIKES)
    assert index.keyword("mountain-200")[0] == "product:mountain-200"
    assert index.keyword("Tell me about the Road-150")[0] == "product:road-150"
    assert index.keyword("the 200") == ["product:mountain-200"]        # the number alone, not "-200"


def test_words_match_by_their_stem_and_questions_are_never_operators(open_index: OpenIndex) -> None:
    index = open_index()
    index.sync(BIKES)
    assert index.keyword("winner competitions") == ["product:road-150"]
    for text in ("", "the of", "AND OR NOT !", "a & b | (c", "'; DROP TABLE chunks; --"):
        assert isinstance(index.keyword(text), list)
    assert len(index.chunks()) == 3


def test_both_searches_rank_the_right_chunk_first(open_index: OpenIndex) -> None:
    index = open_index()
    index.sync(BIKES)
    top = index.retrieve("Which light uses AAA batteries?", k=2).hits[0]
    assert (top.chunk.id, top.keyword_rank, top.vector_rank) == ("product:taillight", 1, 1)
    assert 0 < top.cosine <= 1


def test_the_cosine_is_the_same_number_on_every_store(open_index: OpenIndex) -> None:
    index = open_index()
    index.sync(BIKES)
    embedder = FakeEmbedder()
    question = embedder.embed(["night riding light"], kind="query")[0]
    want = {}
    for chunk, vector in zip(BIKES, embedder.embed([c.body for c in BIKES], kind="document"), strict=True):
        want[chunk.id] = sum(a * b for a, b in zip(question, vector, strict=True))
    assert dict(index.vector(question)) == pytest.approx(want, abs=1e-5)


def test_extra_queries_add_lists_and_keep_the_questions_own_ranks(open_index: OpenIndex) -> None:
    index = open_index()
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
def test_a_caller_sees_only_the_chunks_stamped_for_them(open_index: OpenIndex, readers: set[str] | None,
                                                        want: set[str]) -> None:
    index = open_index()
    index.sync(LOCKS)
    found = index.retrieve(QUESTION, k=10, scope=SearchScope(readers=readers))
    assert {chunk_id.split(":")[1] for chunk_id in ids(found)} == want


def test_an_unusual_reader_stamp_stays_closed_or_open_as_written(open_index: OpenIndex) -> None:
    index = open_index()
    index.sync([product("nobody", "Nobody-1", "Cable lock keys.", readers=[]),
                product("one", "One-1", "Cable lock keys.", readers="finance"),
                product("null", "Null-1", "Cable lock keys.", readers=None)])
    assert ids(index.retrieve(QUESTION)) == ["product:null"]
    finance = index.retrieve(QUESTION, scope=SearchScope(readers={"finance"}))
    assert set(ids(finance)) == {"product:null", "product:one"}


def test_a_hidden_chunk_never_takes_a_rank(open_index: OpenIndex) -> None:
    index = open_index()
    index.sync([*LOCKS, product("secret", "Secret-1", "Cable lock keys.", readers=["board"])])
    hidden = index.retrieve(QUESTION, k=10, scope=SearchScope(readers={"finance"}))
    assert "product:secret" not in ids(hidden)
    assert min(hit.keyword_rank for hit in hidden.hits if hit.keyword_rank) == 1
    assert min(hit.vector_rank for hit in hidden.hits if hit.vector_rank) == 1


def test_a_named_product_narrows_the_search(open_index: OpenIndex) -> None:
    index = open_index()
    flyer = uploaded(1, "Ten percent off this month.", mentions={MODEL: ["Mountain-200"]})
    index.sync([*BIKES, flyer])
    found = index.retrieve("How many gears?", k=5, scope=SearchScope(entities={MODEL: ["Mountain-200"]}))
    assert set(ids(found)) == {"product:mountain-200", "doc:flyer:1"}
    assert found.filtered_by == {MODEL: ["Mountain-200"]} and not found.filter_dropped


def test_a_product_filter_that_matches_nothing_is_dropped_but_readers_stay(open_index: OpenIndex) -> None:
    index = open_index()
    index.sync(LOCKS)
    scope = SearchScope(entities={MODEL: ["Hr-1"]}, readers={"finance"})
    found = index.retrieve(QUESTION, k=10, scope=scope)
    assert found.filter_dropped and found.filtered_by == {}
    assert set(ids(found)) == {"product:open", "product:public", "product:finance"}


def test_only_is_strict_and_an_empty_scope_pays_nothing(open_index: OpenIndex) -> None:
    index = open_index()
    index.sync(LOCKS)
    scope = SearchScope(only={"product:hr", "product:open"}, readers={"finance"})
    assert ids(index.retrieve(QUESTION, k=10, scope=scope)) == ["product:open"]
    for scope in (SearchScope(only=set()), SearchScope(only={"product:hr"}, readers={"finance"}),
                  SearchScope(only={"product:open"}, entities={MODEL: ["Hr-1"]})):
        before = index.embedder.tokens
        assert index.retrieve(QUESTION, k=10, scope=scope).hits == []
        assert index.embedder.tokens == before


# --- the uploaded documents' rows (ADR-0038) ----------------------------------------------

def test_adopt_copies_rows_and_pays_nothing(open_index: OpenIndex, tmp_path: Path) -> None:
    index = open_index()
    index.sync(BIKES)
    spent = index.embedder.tokens
    published = build_file(tmp_path / "one.sqlite", [uploaded(1), uploaded(2)])
    first = index.adopt(published, "doc")
    assert first == {"source": "doc", "rows": 2, "deleted": 0, "added": 2, "changed": 0}
    assert index.embedder.tokens == spent
    assert set(index.keyword("zorbulax")) == {"doc:flyer:1", "doc:flyer:2"}
    newer = [uploaded(1, "about quuxify racks"), uploaded(2, readers=["hr"])]
    out = index.adopt(build_file(tmp_path / "two.sqlite", newer), "doc")
    assert (out["changed"], out["added"], out["deleted"]) == (1, 0, 0)
    assert index.keyword("quuxify") == ["doc:flyer:1"]
    assert {c.id: c.meta for c in index.chunks()}["doc:flyer:2"]["readers"] == ["hr"]
    assert index.adopt(build_file(tmp_path / "three.sqlite", [uploaded(1)]), "doc")["deleted"] == 1
    assert index.drop_source("doc") == 1 and len(index.chunks()) == 3


def test_adopt_refuses_another_model_and_a_taken_id(open_index: OpenIndex, tmp_path: Path) -> None:
    index = open_index()
    index.sync(BIKES)
    with pytest.raises(ValueError, match="fake-other"):
        index.adopt(build_file(tmp_path / "other.sqlite", [uploaded(1)], OtherModel()), "doc")
    taken = Chunk("product:taillight", "doc", "Flyer", "takes over a product's id")
    with pytest.raises(ValueError, match="already used"):
        index.adopt(build_file(tmp_path / "taken.sqlite", [taken]), "doc")
    assert {chunk.id for chunk in index.chunks()} == {chunk.id for chunk in BIKES}


# --- several callers ---------------------------------------------------------------------

def test_many_threads_get_the_same_answers_as_one(open_index: OpenIndex) -> None:
    index = open_index()
    index.sync([*BIKES, *LOCKS])
    questions = ["race winners", "night batteries", QUESTION, "gears"] * 3
    want = [ids(index.retrieve(q, k=4)) for q in questions]
    with ThreadPoolExecutor(max_workers=6) as pool:
        assert list(pool.map(lambda q: ids(index.retrieve(q, k=4)), questions)) == want


# --- what only a shared database has to get right ------------------------------------------

@pytest.fixture
def shared(open_index: OpenIndex) -> OpenIndex:
    index = open_index()
    if isinstance(index, DocIndex):
        pytest.skip("a SQLite file belongs to one process")
    return open_index


def test_a_second_copy_starting_up_keeps_the_uploaded_rows(shared: OpenIndex, tmp_path: Path) -> None:
    first = shared()
    first.sync(BIKES)
    first.adopt(build_file(tmp_path / "one.sqlite", [uploaded(1)]), "doc")
    stats = shared().sync(BIKES)                          # a new copy of the service starts
    assert stats["deleted"] == 0 and stats["unchanged"] == 3
    assert first.keyword("zorbulax") == ["doc:flyer:1"]


def test_copies_that_start_together_embed_the_text_once(shared: OpenIndex) -> None:
    copies = [shared() for _ in range(4)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        stats = list(pool.map(lambda index: index.sync(BIKES), copies))
    assert sorted(s["added"] for s in stats) == [0, 0, 0, 3]
    assert sum(1 for s in stats if s["embed_tokens"]) == 1


def test_a_failed_sync_leaves_the_old_index_in_place(shared: OpenIndex) -> None:
    class Broken(FakeEmbedder):
        def embed(self, texts: list[str], kind: str) -> list[list[float]]:
            raise RuntimeError("the model is down")

    shared().sync(BIKES)
    with pytest.raises(RuntimeError, match="the model is down"):
        shared(Broken()).sync([product("new", "New-1", "A new text.")])
    assert len(shared().chunks()) == 3


def test_going_back_to_the_old_model_finds_its_rows(shared: OpenIndex) -> None:
    shared().sync(BIKES)
    shared(OtherModel()).sync(LOCKS)
    assert {c.id for c in shared().chunks()} == {c.id for c in BIKES}


def test_an_index_name_is_a_plain_name_and_nothing_else() -> None:
    from agentic_reporting.doc_index_pg import table_name
    with pytest.raises(ValueError, match="index name"):
        table_name('docs"; DROP TABLE state; --', FakeEmbedder())
