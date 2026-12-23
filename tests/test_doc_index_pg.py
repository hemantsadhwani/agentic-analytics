"""What the contract (``test_doc_index_contract.py``) does not cover: which index opens, how the
upload copy behaves on a shared database, and the parts only Postgres has (ADR-0040).

The Postgres tests need ``TEST_POSTGRES_URL``, a throwaway database with pgvector.
"""

from __future__ import annotations

import os
import random
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentic_reporting import doc_index_pg, embeddings
from agentic_reporting.doc_index import DocIndex, open_index
from agentic_reporting.doc_index_pg import PostgresDocIndex, table_name
from agentic_reporting.doc_search import CANDIDATES, SearchScope
from agentic_reporting.documents import Chunk
from agentic_reporting.embeddings import BedrockEmbedder, FakeEmbedder
from agentic_reporting.remote_index import SOURCE, RemoteDocs

MODEL = "DimProduct.ModelName"
WORDS = ("bike", "lock", "cable", "night", "light", "rack", "frame", "wheel", "race", "trail", "glove")


def note(number: int, text: str, **meta: Any) -> Chunk:
    return Chunk(f"note:{number:04d}", "note", f"Note {number}", text, {MODEL: f"M-{number % 7}"}, meta)


def many_notes(count: int) -> list[Chunk]:
    """Notes with random words; every tenth is for finance only, every fifteenth names a product."""
    draw = random.Random(11)
    notes = []
    for number in range(count):
        meta: dict[str, Any] = {"readers": ["finance"]} if number % 10 == 0 else {}
        if number % 15 == 0:
            meta["mentions"] = {MODEL: ["M-3"]}
        notes.append(note(number, " ".join(draw.choices(WORDS, k=8)), **meta))
    return notes


@pytest.fixture
def postgres() -> Iterator[PostgresDocIndex]:
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("TEST_POSTGRES_URL is not set: no throwaway Postgres with pgvector")
    index = PostgresDocIndex(url, f"t_{uuid.uuid4().hex[:12]}", FakeEmbedder())
    yield index
    index.drop()


# --- which index opens -----------------------------------------------------------------------

def test_without_the_setting_the_index_is_the_same_sqlite_file(tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DOC_INDEX_URL", raising=False)
    index = open_index(tmp_path, "adventureworks", "fake")
    index.close()
    assert isinstance(index, DocIndex)
    assert (tmp_path / "docs_adventureworks_fake.sqlite").is_file()


def test_with_the_setting_the_index_is_in_postgres(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    opened = []
    monkeypatch.setattr(doc_index_pg, "PostgresDocIndex",
                        lambda url, name, embedder: opened.append((url, name, embedder.model_id)))
    monkeypatch.setenv("DOC_INDEX_URL", "postgresql://db/documents")
    open_index(tmp_path, "adventureworks", "fake")
    assert opened == [("postgresql://db/documents", "adventureworks", FakeEmbedder.model_id)]
    assert list(tmp_path.iterdir()) == []


def test_each_model_and_vector_size_has_its_own_table() -> None:
    titan = [BedrockEmbedder(embeddings.EMBEDDERS["titan"], dim=dim) for dim in (512, 1024)]
    names = {table_name("adventureworks", embedder) for embedder in (*titan, FakeEmbedder())}
    assert len(names) == 3
    assert all(len(f"{name}_vector") <= 63 for name in names)      # Postgres cuts longer names


def test_a_cohere_embedder_states_its_real_vector_size() -> None:
    assert BedrockEmbedder(embeddings.EMBEDDERS["cohere"]).dim == 1024


# --- the uploaded rows on a shared index -------------------------------------------------------

class NoFile:
    """An ``IndexCache`` that found no index file, or could not ask."""

    def __init__(self, state: str) -> None:
        self.state = state

    def current(self) -> None:
        return None


class SharedIndex(DocIndex):
    """Stands in for the shared database: its rows were there before this copy started."""
    shared = True


class Docs:
    def __init__(self, index: Any) -> None:
        self.index, self.chunks = index, index.chunks()


@pytest.mark.parametrize("state,left", [("no index", 0), ("check failed: Timeout", 1)])
def test_a_new_copy_removes_rows_of_documents_deleted_while_none_ran(tmp_path: Path, state: str,
                                                                     left: int) -> None:
    index = SharedIndex(tmp_path / "docs.sqlite", FakeEmbedder())
    index.sync([note(1, "a cable lock"), Chunk("doc:old:1", SOURCE, "Old flyer", "deleted last week")])
    docs = RemoteDocs(Docs(index), NoFile(state)).current()
    index.close()
    assert sum(1 for chunk in docs.chunks if chunk.source == SOURCE) == left


# --- only Postgres ---------------------------------------------------------------------------

def test_both_stores_allow_the_same_rows_under_any_scope(postgres: PostgresDocIndex, tmp_path: Path) -> None:
    notes = many_notes(60)
    sqlite = DocIndex(tmp_path / "docs.sqlite", FakeEmbedder())
    for index in (sqlite, postgres):
        index.sync(notes)
    draw = random.Random(5)
    for _ in range(40):
        scope = SearchScope(
            entities=draw.choice([None, {}, {MODEL: ["M-3"]}, {MODEL: ["M-1", "M-2"]}, {MODEL: ["none"]},
                                  {"Other.Column": ["M-3"]}]),
            only=draw.choice([None, {n.id for n in draw.sample(notes, 9)}]),
            readers=draw.choice([None, set(), {"finance"}, {"hr"}]))
        question = " ".join(draw.sample(WORDS, 2))
        one, other = (index.retrieve(question, k=100, scope=scope) for index in (sqlite, postgres))
        assert (one.filtered_by, one.filter_dropped) == (other.filtered_by, other.filter_dropped), scope
        assert [(h.vector_rank, h.cosine) for h in by_vector(one)] == \
            [(h.vector_rank, h.cosine) for h in by_vector(other)], scope
        assert {h.chunk.id for h in by_vector(one)} == {h.chunk.id for h in by_vector(other)}, scope
    sqlite.close()


def by_vector(found: Any) -> list[Any]:
    return sorted((hit for hit in found.hits if hit.vector_rank), key=lambda hit: hit.vector_rank)


def test_a_question_without_a_word_gives_numbers_not_nan(postgres: PostgresDocIndex, tmp_path: Path) -> None:
    sqlite = DocIndex(tmp_path / "docs.sqlite", FakeEmbedder())
    for index in (sqlite, postgres):
        index.sync(many_notes(5))
    one, other = (index.retrieve("???") for index in (sqlite, postgres))
    sqlite.close()
    assert one == other and other.max_cosine == 0.0


def test_the_approximate_index_returns_what_the_full_comparison_does(
        postgres: PostgresDocIndex, monkeypatch: pytest.MonkeyPatch) -> None:
    postgres.sync(many_notes(300))
    scope = SearchScope(entities={MODEL: ["M-3"]}, readers={"hr"})
    exact = postgres.retrieve("night light", k=100, scope=scope)
    monkeypatch.setattr(doc_index_pg, "EXACT_ROWS", 25)           # the 60 allowed rows are now "many"
    approximate = postgres.retrieve("night light", k=100, scope=scope)
    assert [h.cosine for h in by_vector(approximate)] == [h.cosine for h in by_vector(exact)]
    assert all("readers" not in hit.chunk.meta for hit in approximate.hits)


def test_a_search_that_hnsw_gives_up_on_is_finished_by_comparing_every_row(
        postgres: PostgresDocIndex, monkeypatch: pytest.MonkeyPatch) -> None:
    far = [note(number, "glove", readers=["hr"]) for number in range(300, 330)]
    hidden = [note(number, "night light", readers=["finance"]) for number in range(300)]
    postgres.sync([*hidden, *far])
    monkeypatch.setattr(doc_index_pg, "EXACT_ROWS", 25)
    monkeypatch.setattr(doc_index_pg, "SCAN_ROWS", 1)             # HNSW stops among the hidden rows
    found = postgres.retrieve("night light", k=100, scope=SearchScope(readers={"hr"}))
    assert len(by_vector(found)) == CANDIDATES


def test_readers_see_the_old_rows_until_a_sync_is_complete(postgres: PostgresDocIndex) -> None:
    postgres.sync([note(1, "a cable lock")])
    seen: list[list[str]] = []

    class Watching(FakeEmbedder):
        def embed(self, texts: list[str], kind: str) -> list[list[float]]:
            seen.append([chunk.id for chunk in postgres.chunks()])        # another reader, mid-sync
            return super().embed(texts, kind)

    name = postgres.table.split("_")
    writer = PostgresDocIndex(postgres.url, f"{name[1]}_{name[2]}", Watching())
    writer.sync([note(2, "a bike rack")])
    assert seen == [["note:0001"]]
    assert [chunk.id for chunk in postgres.chunks()] == ["note:0002"]


def test_adopting_the_same_file_again_writes_nothing(postgres: PostgresDocIndex, tmp_path: Path) -> None:
    published = DocIndex(tmp_path / "published.sqlite", FakeEmbedder())
    published.sync([Chunk(f"doc:flyer:{n}", SOURCE, f"Row {n}", "a flyer") for n in range(3)])
    published.close()

    def versions() -> list[Any]:
        with postgres._connect() as conn:
            return conn.execute(f"SELECT id, xmin::text FROM {postgres.table} ORDER BY id").fetchall()

    postgres.adopt(tmp_path / "published.sqlite", SOURCE)
    before = versions()
    assert postgres.adopt(tmp_path / "published.sqlite", SOURCE)["changed"] == 0
    assert versions() == before and len(before) == 3


def test_text_with_a_nul_character_is_stored_and_found(postgres: PostgresDocIndex) -> None:
    postgres.sync([note(1, "a cable\x00lock from a PDF")])
    assert postgres.keyword("lock") == ["note:0001"]
    assert postgres.sync([note(1, "a cable\x00lock from a PDF")])["unchanged"] == 1
