"""``infra/document_index.py``: the deploy makes the index once, fills it, adds the uploads it lacks and
says when a golden question loses its chunk. Offline: the index in memory, a folder store."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from agentic_reporting.data.doc_index import CATALOGUE, SETTINGS, DocIndex, memory_index
from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.embeddings import FakeEmbedder
from agentic_reporting.data.ingest.workspace import LocalStore, chunks_key, put_chunks

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "infra"))

import document_index  # noqa: E402

needs_warehouse = pytest.mark.skipif(not document_index.DB.is_file(),
                                     reason="needs samples/adventureworks.sqlite")


class Account:
    """The bucket and index calls of the AWS client."""

    class exceptions:  # noqa: N801  boto3's own name
        class NotFoundException(Exception):
            pass

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.made: set[str] = set()

    def _get(self, name: str) -> None:
        if name not in self.made:
            raise self.exceptions.NotFoundException(name)

    def get_vector_bucket(self, **kw: Any) -> None:
        self._get(kw["vectorBucketName"])

    def get_index(self, **kw: Any) -> None:
        self._get(kw["indexName"])

    def create_vector_bucket(self, **kw: Any) -> None:
        self.calls.append(("bucket", kw))
        self.made.add(kw["vectorBucketName"])

    def create_index(self, **kw: Any) -> None:
        self.calls.append(("index", kw))
        self.made.add(kw["indexName"])


def upload(doc_id: str) -> Chunk:
    return Chunk(f"doc:{doc_id}:1", "doc", f"{doc_id}, page 1", "A flyer about zorbulax racks.",
                 meta={"readers": ["all"]})


def test_the_bucket_and_the_index_are_made_once() -> None:
    aws, index = Account(), memory_index(FakeEmbedder())
    first = document_index.ensure(aws, "aref-dev-vectors-1", index, {"project": "agentic-ref"})
    assert first == ["bucket aref-dev-vectors-1", f"index {index.name}"]
    assert document_index.ensure(aws, "aref-dev-vectors-1", index, {}) == []
    (_, bucket), (_, made) = aws.calls
    assert bucket["tags"] == {"project": "agentic-ref"}
    assert made["dimension"] == FakeEmbedder.dim
    assert made["metadataConfiguration"] == SETTINGS["metadataConfiguration"]


@pytest.fixture
def filled(tmp_path: Path) -> tuple[DocIndex, LocalStore, dict[str, Any]]:
    index, store = memory_index(FakeEmbedder()), LocalStore(tmp_path / "docs")
    put_chunks(store, chunks_key("flyer"), [upload("flyer")])
    return index, store, document_index.fill(index, store)


@needs_warehouse
def test_a_fill_writes_the_products_chunks_and_the_uploads_it_lacks(filled: Any) -> None:
    index, store, first = filled
    assert first["uploads_added"] == ["flyer"] and first["added"] == index.parts()[CATALOGUE] > 100
    put_chunks(store, chunks_key("menu"), [upload("menu")])
    again = document_index.fill(index, store)
    assert again["uploads_added"] == ["menu"] and again["embed_tokens"] == 0 and again["deleted"] == 0


@needs_warehouse
def test_the_check_finds_every_golden_chunk_and_names_a_lost_one(filled: Any) -> None:
    index, _, _ = filled
    assert document_index.not_found(index) == []
    index.sync([chunk for chunk in index.chunks(CATALOGUE) if "taillight" not in chunk.id])
    assert any("Taillight" in question for question in document_index.not_found(index))
