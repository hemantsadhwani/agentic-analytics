"""ingest.indexer: the documents' index is rebuilt from the chunk files, embeds only what
changed, never holds a quarantined chunk, and loses a race without losing a document. Offline:
a folder store and the fake embedder."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from agentic_reporting.doc_index import DocIndex
from agentic_reporting.documents import Chunk
from agentic_reporting.embeddings import FakeEmbedder, get_embedder
from agentic_reporting.ingest import indexer
from agentic_reporting.ingest.model import Quarantined, sha256
from agentic_reporting.ingest.workspace import (
    INDEX_KEY,
    LocalStore,
    chunks_key,
    put_chunks,
    put_quarantine,
    quarantine_key,
)

ROOT = Path(__file__).resolve().parent.parent
AW = ROOT / "samples" / "adventureworks.sqlite"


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


def index_rows(store: LocalStore, tmp_path: Path) -> dict[str, str]:
    """id -> source of the PUBLISHED index (a copy, opened and closed again)."""
    data = store.get(INDEX_KEY)
    assert data is not None
    path = tmp_path / f"read-{sha256(data)[:12]}.sqlite"
    path.write_bytes(data)
    conn = sqlite3.connect(path)
    try:
        return dict(conn.execute("SELECT id, source FROM chunks").fetchall())
    finally:
        conn.close()


@pytest.fixture
def store(tmp_path) -> LocalStore:
    s = LocalStore(tmp_path / "store")
    put_chunks(s, chunks_key("a"), [ck("a", 0), ck("a", 1)])
    put_chunks(s, chunks_key("b"), [ck("b", 0)])
    return s


@pytest.fixture
def work(tmp_path) -> Path:
    p = tmp_path / "work"
    p.mkdir()
    return p


# --- builds -------------------------------------------------------------------------------------


def test_first_build_indexes_every_chunk_file_and_writes_the_manifest(store, work, tmp_path):
    stats = indexer.rebuild(store, db=None, embedder=get_embedder("fake"), workdir=work)
    assert (stats["added"], stats["chunks"], stats["attempt"]) == (3, 3, 1)
    assert stats["documents"] == {"a": 2, "b": 1}
    assert index_rows(store, tmp_path) == {"doc:a:p1:t0": "doc", "doc:a:p1:t1": "doc", "doc:b:p1:t0": "doc"}
    manifest = indexer.read_manifest(store)
    assert manifest["chunks"] == 3 and manifest["documents"] == {"a": 2, "b": 1}
    assert manifest["embed_model"] == FakeEmbedder.model_id and manifest["own_sources"] == 0
    assert manifest["bytes"] == len(store.get(INDEX_KEY))


def test_second_build_embeds_nothing(store, work):
    emb = Counting()
    indexer.rebuild(store, db=None, embedder=emb, workdir=work)
    before = len(emb.texts)
    stats = indexer.rebuild(store, db=None, embedder=emb, workdir=work)
    assert (stats["added"], stats["updated"], stats["unchanged"], stats["embed_tokens"]) == (0, 0, 3, 0)
    assert len(emb.texts) == before


def test_changed_chunk_re_embeds_only_itself(store, work, tmp_path):
    emb = Counting()
    indexer.rebuild(store, db=None, embedder=emb, workdir=work)
    emb.texts.clear()
    put_chunks(store, chunks_key("a"), [ck("a", 0), ck("a", 1, "a new text about mountain frames")])
    stats = indexer.rebuild(store, db=None, embedder=emb, workdir=work)
    assert (stats["added"], stats["updated"], stats["unchanged"]) == (0, 1, 2)
    assert emb.texts == [ck("a", 1, "a new text about mountain frames").body]


def test_restamp_only_is_not_re_embedded(store, work):
    emb = Counting()
    indexer.rebuild(store, db=None, embedder=emb, workdir=work)
    emb.texts.clear()
    moved = ck("b", 0)
    moved.meta["readers"] = ["finance"]
    put_chunks(store, chunks_key("b"), [moved])
    stats = indexer.rebuild(store, db=None, embedder=emb, workdir=work)
    assert stats["restamped"] == 1 and emb.texts == []


def test_removed_chunk_file_deletes_its_rows(store, work, tmp_path):
    indexer.rebuild(store, db=None, embedder=get_embedder("fake"), workdir=work)
    store.delete(chunks_key("a"))
    stats = indexer.rebuild(store, db=None, embedder=get_embedder("fake"), workdir=work)
    assert stats["deleted"] == 2 and stats["documents"] == {"b": 1}
    assert set(index_rows(store, tmp_path)) == {"doc:b:p1:t0"}


def test_workdir_is_left_empty(store, work):
    indexer.rebuild(store, db=None, embedder=get_embedder("fake"), workdir=work)
    put_chunks(store, chunks_key("c"), [ck("c", 0), ck("c", 0)])         # rejected build
    with pytest.raises(indexer.IndexRejected):
        indexer.rebuild(store, db=None, embedder=get_embedder("fake"), workdir=work)
    assert list(work.iterdir()) == []            # no temp folder kept open by SQLite (Windows)


def test_missing_workdir_is_created(store, tmp_path):
    indexer.rebuild(store, db=None, embedder=get_embedder("fake"), workdir=tmp_path / "not-yet")


# --- the gate -----------------------------------------------------------------------------------


def test_quarantined_id_in_a_chunk_file_is_not_indexed(store, work, tmp_path):
    put_quarantine(store, quarantine_key("a"), [Quarantined(id="doc:a:p1:t1", reason="injection",
                                                            detail="ignore all")])
    stats = indexer.rebuild(store, db=None, embedder=get_embedder("fake"), workdir=work)
    assert "doc:a:p1:t1" not in index_rows(store, tmp_path)
    assert stats["chunks"] == 2


def test_manifest_counts_what_is_indexed_when_a_chunk_file_holds_a_banned_id(store, work):
    put_quarantine(store, quarantine_key("a"), [Quarantined(id="doc:a:p1:t1", reason="pii", detail="x")])
    indexer.rebuild(store, db=None, embedder=get_embedder("fake"), workdir=work)
    manifest = indexer.read_manifest(store)
    assert manifest["own_sources"] == 0
    assert sum(manifest["documents"].values()) == manifest["chunks"]


def test_verify_refuses_a_banned_id_in_the_index(tmp_path):
    idx = DocIndex(tmp_path / "i.sqlite", get_embedder("fake"))
    try:
        idx.sync([ck("a", 0), ck("a", 1)])
        indexer.verify(idx, [ck("a", 0), ck("a", 1)], set())
        with pytest.raises(indexer.IndexRejected, match="quarantined"):
            indexer.verify(idx, [ck("a", 0), ck("a", 1)], {"doc:a:p1:t1"})
        with pytest.raises(indexer.IndexRejected, match="missing"):
            indexer.verify(idx, [ck("a", 0), ck("a", 1), ck("a", 2)], set())
        with pytest.raises(indexer.IndexRejected, match="extra"):
            indexer.verify(idx, [ck("a", 0)], set())
    finally:
        idx.close()


def test_duplicate_ids_are_rejected_and_the_old_index_stays(store, work):
    indexer.rebuild(store, db=None, embedder=get_embedder("fake"), workdir=work)
    old = store.get(INDEX_KEY)
    put_chunks(store, chunks_key("c"), [ck("a", 0)])            # c claims a's chunk id
    with pytest.raises(indexer.IndexRejected, match="duplicate"):
        indexer.rebuild(store, db=None, embedder=get_embedder("fake"), workdir=work)
    assert store.get(INDEX_KEY) == old


def test_wanted_chunks_lists_documents_and_banned_ids(store):
    put_quarantine(store, quarantine_key("b"), [Quarantined(id="doc:b:p1:t9", reason="pii", detail="x")])
    chunks, per_doc, banned = indexer.wanted_chunks(store, None)
    assert [c.id for c in chunks] == ["doc:a:p1:t0", "doc:a:p1:t1", "doc:b:p1:t0"]
    assert per_doc == {"a": 2, "b": 1} and banned == {"doc:b:p1:t9"}


# --- two runs at once ---------------------------------------------------------------------------


class RacingStore(LocalStore):
    """Before its first conditional write of the index, another writer lands document ``c`` and
    publishes a whole index. The first write then holds a stale tag and must lose."""

    def __init__(self, root: Path, work: Path) -> None:
        super().__init__(root)
        self.work, self.raced, self.tries = work, False, 0

    def put_if(self, key: str, data: bytes, content_type: str, *, tag: str | None) -> bool:
        if key == INDEX_KEY:
            self.tries += 1
        if key == INDEX_KEY and not self.raced:
            self.raced = True
            other = LocalStore(self.root)
            put_chunks(other, chunks_key("c"), [ck("c", 0)])
            indexer.rebuild(other, db=None, embedder=get_embedder("fake"), workdir=self.work)
        return super().put_if(key, data, content_type, tag=tag)


def test_lost_race_is_retried_and_both_writers_documents_survive(tmp_path, work):
    s = RacingStore(tmp_path / "store", work)
    put_chunks(s, chunks_key("a"), [ck("a", 0)])
    indexer.rebuild(LocalStore(s.root), db=None, embedder=get_embedder("fake"), workdir=work)
    put_chunks(s, chunks_key("b"), [ck("b", 0)])                 # our run: document b
    emb = Counting()
    stats = indexer.rebuild(s, db=None, embedder=emb, workdir=work)
    assert stats["attempt"] == 2 and s.tries == 2
    assert set(index_rows(s, tmp_path)) == {"doc:a:p1:t0", "doc:b:p1:t0", "doc:c:p1:t0"}
    assert stats["added"] == 0                     # round two starts from the winner's file
    assert indexer.read_manifest(s)["documents"] == {"a": 1, "b": 1, "c": 1}


class FinishesBetween(LocalStore):
    """Another run changes a document and publishes, after this run listed the chunks and before
    it reads the index. This run's list is then old, so its write must not win."""

    def __init__(self, root: Path, work: Path, change: Callable[[LocalStore], None]) -> None:
        super().__init__(root)
        self.work, self.change, self.listed, self.raced = work, change, False, False

    def keys(self, prefix: str) -> list[str]:
        found = super().keys(prefix)
        self.listed = self.listed or prefix == "chunks/"
        return found

    def get_with_tag(self, key: str) -> Any:
        self._race(key)
        return super().get_with_tag(key)

    def put_if(self, key: str, data: bytes, content_type: str, *, tag: str | None) -> bool:
        self._race(key)
        return super().put_if(key, data, content_type, tag=tag)

    def _race(self, key: str) -> None:
        if key != INDEX_KEY or not self.listed or self.raced:
            return
        self.raced = True
        other = LocalStore(self.root)
        self.change(other)
        indexer.rebuild(other, db=None, embedder=get_embedder("fake"), workdir=self.work)


@pytest.mark.parametrize("change,want", [
    (lambda s: s.delete(chunks_key("a")), {"doc:b:p1:t0"}),
    (lambda s: put_chunks(s, chunks_key("c"), [ck("c", 0)]), {"doc:a:p1:t0", "doc:b:p1:t0", "doc:c:p1:t0"}),
], ids=["a deleted document stays deleted", "a new document stays"])
def test_a_run_that_finishes_after_our_listing_is_not_overwritten(tmp_path, work, change, want):
    s = FinishesBetween(tmp_path / "store", work, change)
    put_chunks(s, chunks_key("a"), [ck("a", 0)])
    indexer.rebuild(LocalStore(s.root), db=None, embedder=get_embedder("fake"), workdir=work)
    put_chunks(s, chunks_key("b"), [ck("b", 0)])
    indexer.rebuild(s, db=None, embedder=get_embedder("fake"), workdir=work)
    assert s.raced and set(index_rows(s, tmp_path)) == want


class AlwaysLoses(LocalStore):
    def put_if(self, key: str, data: bytes, content_type: str, *, tag: str | None) -> bool:
        return False


def test_index_busy_after_tries(store, work):
    s = AlwaysLoses(store.root)
    with pytest.raises(indexer.IndexBusy):
        indexer.rebuild(s, db=None, embedder=get_embedder("fake"), workdir=work, tries=2)
    assert s.get(INDEX_KEY) is None and indexer.read_manifest(s) is None


def test_manifest_describes_the_published_index_after_a_lost_race(tmp_path, work):
    # The manifest is a row inside the index file, so it travels in the same conditional write:
    # a slower run can never leave a manifest that describes another run's index.
    s = RacingStore(tmp_path / "store", work)
    put_chunks(s, chunks_key("b"), [ck("b", 0), ck("b", 1)])
    indexer.rebuild(s, db=None, embedder=get_embedder("fake"), workdir=work)
    manifest = indexer.read_manifest(s)
    assert manifest["chunks"] == len(index_rows(s, tmp_path)) == 3
    assert manifest["documents"] == {"b": 2, "c": 1}


# --- with the warehouse: the product's own sources in the same file -----------------------------


@pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite")
def test_with_db_the_products_own_chunks_are_in_the_file(store, work, tmp_path):
    stats = indexer.rebuild(store, db=AW, embedder=get_embedder("fake"), workdir=work)
    rows = index_rows(store, tmp_path)
    own = {i for i, src in rows.items() if src != "doc"}
    assert own and {"doc:a:p1:t0", "doc:a:p1:t1", "doc:b:p1:t0"} <= set(rows)
    manifest = indexer.read_manifest(store)
    assert manifest["own_sources"] == len(own) and stats["chunks"] == len(rows)
