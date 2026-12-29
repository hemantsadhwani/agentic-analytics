"""ingest.indexer: a document's part of the index follows its chunk file, embeds only what changed,
never holds a quarantined chunk, and ends right when two runs overlap. Offline: a folder store, the
index in memory and the fake embedder."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

import pytest

from agentic_reporting.data.doc_index import CATALOGUE, DocIndex, memory_index
from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.embeddings import FakeEmbedder
from agentic_reporting.data.ingest import indexer
from agentic_reporting.data.ingest.model import Quarantined
from agentic_reporting.data.ingest.workspace import (
    LocalStore,
    chunks_key,
    put_chunks,
    put_quarantine,
    quarantine_key,
)


class Counting:
    """The fake embedder, recording every text it was asked to embed."""

    model_id, dim = FakeEmbedder.model_id, FakeEmbedder.dim

    def __init__(self) -> None:
        self.inner = FakeEmbedder()
        self.texts: list[str] = []
        self.tokens, self.cost_usd = 0, 0.0
        self._lock = threading.Lock()

    def embed(self, texts: list[str], kind: str) -> list[list[float]]:
        with self._lock:
            self.texts += texts
            out = self.inner.embed(texts, kind)
            self.tokens = self.inner.tokens
        return out

    def embed_with_cost(self, texts: list[str], kind: str) -> tuple[list[list[float]], float]:
        return self.embed(texts, kind), 0.0


def ck(doc: str, n: int, text: str | None = None) -> Chunk:
    return Chunk(id=f"doc:{doc}:p1:t{n}", source="doc", title=f"{doc}, page 1",
                 text=text or f"{doc} paragraph {n} about touring bikes and helmets",
                 meta={"readers": ["all"], "doc": doc, "page": 1})


def held(index: DocIndex) -> set[str]:
    return {chunk.id for chunk in index.chunks()}


@pytest.fixture
def store(tmp_path) -> LocalStore:
    s = LocalStore(tmp_path / "store")
    put_chunks(s, chunks_key("a"), [ck("a", 0), ck("a", 1)])
    put_chunks(s, chunks_key("b"), [ck("b", 0)])
    return s


@pytest.fixture
def index() -> DocIndex:
    return memory_index(Counting())


# --- one run ------------------------------------------------------------------------------------


def test_a_document_is_published_as_its_own_part(store, index):
    stats = indexer.publish(store, index, "a")
    assert (stats["added"], stats["chunks"], stats["attempt"]) == (2, 2, 1)
    indexer.publish(store, index, "b")
    assert index.parts() == {"doc:a": 2, "doc:b": 1}


def test_a_second_run_embeds_nothing(store, index):
    indexer.publish(store, index, "a")
    index.embedder.texts.clear()
    stats = indexer.publish(store, index, "a")
    assert (stats["added"], stats["updated"], stats["unchanged"]) == (0, 0, 2)
    assert index.embedder.texts == []


def test_a_changed_chunk_embeds_only_itself(store, index):
    indexer.publish(store, index, "a")
    index.embedder.texts.clear()
    changed = ck("a", 1, "a new text about mountain frames")
    put_chunks(store, chunks_key("a"), [ck("a", 0), changed])
    stats = indexer.publish(store, index, "a")
    assert (stats["added"], stats["updated"], stats["unchanged"]) == (0, 1, 1)
    assert index.embedder.texts == [changed.body]


def test_new_readers_are_written_without_embedding(store, index):
    indexer.publish(store, index, "b")
    index.embedder.texts.clear()
    moved = ck("b", 0)
    moved.meta["readers"] = ["finance"]
    put_chunks(store, chunks_key("b"), [moved])
    assert indexer.publish(store, index, "b")["restamped"] == 1
    assert index.embedder.texts == [] and index.retrieve("touring helmets").hits == []


def test_a_removed_chunk_file_empties_the_part_and_nothing_else(store, index):
    index.sync([Chunk("product:1", "product", "Lock", "A lock.")])
    for doc_id in ("a", "b"):
        indexer.publish(store, index, doc_id)
    store.delete(chunks_key("a"))
    assert indexer.publish(store, index, "a")["deleted"] == 2
    assert index.parts() == {CATALOGUE: 1, "doc:b": 1}


# --- the gate -----------------------------------------------------------------------------------


@pytest.mark.parametrize("readers", [None, [], "all", [""], [3]])
def test_an_upload_that_does_not_say_who_may_read_it_is_refused(store, index, readers):
    indexer.publish(store, index, "a")
    chunk = ck("a", 0)
    chunk.meta["readers"] = readers
    put_chunks(store, chunks_key("a"), [chunk])
    with pytest.raises(indexer.IndexRejected, match="who may read"):
        indexer.publish(store, index, "a")
    assert held(index) == {"doc:a:p1:t0", "doc:a:p1:t1"}        # the old version stays


def test_a_quarantined_chunk_is_refused(store, index):
    put_quarantine(store, quarantine_key("a"), [Quarantined(id="doc:a:p1:t1", reason="injection",
                                                            detail="ignore all")])
    with pytest.raises(indexer.IndexRejected, match="quarantined"):
        indexer.publish(store, index, "a")
    assert held(index) == set()


def test_an_id_twice_is_refused(store, index):
    put_chunks(store, chunks_key("a"), [ck("a", 0), ck("a", 0)])
    with pytest.raises(indexer.IndexRejected, match="duplicate"):
        indexer.publish(store, index, "a")


def test_a_document_cannot_take_another_documents_chunk(store, index):
    indexer.publish(store, index, "a")
    put_chunks(store, chunks_key("c"), [ck("a", 0)])
    with pytest.raises(ValueError, match="already used"):
        indexer.publish(store, index, "c")
    assert index.parts() == {"doc:a": 2}


# --- two runs of one document at once -------------------------------------------------------------


class Overlap:
    """The index as a slow run sees it: ``newer`` runs once, before or after the slow run's write."""

    def __init__(self, index: DocIndex, newer: Callable[[], None], when: str) -> None:
        self.index, self.newer, self.when, self.done = index, newer, when, False

    def sync(self, chunks: list[Chunk], part: str) -> dict[str, Any]:
        if self.when == "before":
            self._once()
        stats = self.index.sync(chunks, part=part)
        if self.when == "after":
            self._once()
        return stats

    def chunks(self, part: str) -> list[Chunk]:
        return self.index.chunks(part)

    def _once(self) -> None:
        if not self.done:
            self.done = True
            self.newer()


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("newer,want", [([], set()), ([ck("a", 7)], {"doc:a:p1:t7"})],
                         ids=["a delete", "a new version"])
def test_the_newer_file_wins_whichever_run_ends_last(store, index, when, newer, want):
    def newer_run() -> None:
        if newer:
            put_chunks(store, chunks_key("a"), newer)
        else:
            store.delete(chunks_key("a"))
        indexer.publish(store, index, "a")
    stats = indexer.publish(store, Overlap(index, newer_run, when), "a")
    assert stats["attempt"] == 2 and held(index) == want


def test_an_older_run_writing_over_the_newest_one_is_repaired(store, index):
    """The newest run checks what the index holds after its own write, not only its file."""
    def older_write() -> None:
        index.sync([ck("a", 5)], part=indexer.part_of("a"))
    stats = indexer.publish(store, Overlap(index, older_write, "after"), "a")
    assert stats["attempt"] == 2 and held(index) == {"doc:a:p1:t0", "doc:a:p1:t1"}


class AlwaysChanged(LocalStore):
    """Another run replaces the chunk file every time it is read."""
    reads = 0

    def get(self, key: str) -> bytes | None:
        self.reads += 1
        if key == chunks_key("a"):
            put_chunks(self, key, [ck("a", self.reads)])
        return super().get(key)


def test_busy_after_all_tries(store, index):
    with pytest.raises(indexer.IndexBusy):
        indexer.publish(AlwaysChanged(store.root), index, "a", tries=2)
