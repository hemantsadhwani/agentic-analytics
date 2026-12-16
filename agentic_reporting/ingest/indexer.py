"""Layer 6, index: build the documents' index, and replace it only if nobody else did.

    stats = rebuild(store, db=None, embedder=get_embedder("titan"))

**Whose index.** The file this layer writes holds every ingested document's chunks
(``chunks/<doc>.jsonl``), each with its vector. The chat keeps its own index of the product's
sources (product descriptions, promotions, data notes), built into its image at deploy; it
copies this file's rows into that index (``remote_index``, ``DocIndex.adopt``), so a question
searches ONE index in one embedding space. Until the first file is ingested there is no such
object, and the chat is exactly what it was. ``db`` is for a laptop and the evals: with a
warehouse file the product's own sources are indexed into the same file, so one file holds
what the chat ends up searching.

**Only what changed is embedded.** The current index is downloaded and ``DocIndex.sync`` is run
on it: a chunk whose text hash is already there is not embedded again, a chunk that is gone is
deleted, a chunk whose stamps changed is restamped without a model call.

**A gate before the swap.** The new file replaces the old one only after it is checked: no
quarantined chunk is in it, every chunk that should be there is, and it holds no duplicate.
A failed check leaves the old index in place and fails the step.

**Two runs at once.** The replace is conditional (``Store.put_if`` on the tag that was read).
The run that loses reads the winner's file and adds its own chunks: at most ``TRIES`` rounds.
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from typing import Any

from agentic_reporting.documents import Chunk, load_chunks
from agentic_reporting.ingest.workspace import (
    INDEX_KEY,
    MANIFEST_KEY,
    Store,
    get_chunks,
    get_quarantine,
    put_json,
)

TRIES = 4
SQLITE = "application/vnd.sqlite3"


class IndexRejected(RuntimeError):
    """The new index failed its check and was not published. The old one stays."""


class IndexBusy(RuntimeError):
    """Other runs replaced the index ``TRIES`` times in a row. Retried by the state machine."""


def wanted_chunks(store: Store, db: str | Path | None) -> tuple[list[Chunk], dict[str, int], set[str]]:
    """Every chunk the index must hold, how many per document, and the ids it must never hold."""
    chunks: list[Chunk] = []
    if db is not None:
        own, _ = load_chunks(db)
        chunks += own
    per_doc: dict[str, int] = {}
    for key in store.keys("chunks/"):
        doc_id = key[len("chunks/"):-len(".jsonl")]
        mine = get_chunks(store, key)
        per_doc[doc_id] = len(mine)
        chunks += mine
    banned = {q.id for key in store.keys("quarantine/") for q in get_quarantine(store, key)}
    return chunks, per_doc, banned


def verify(index: Any, wanted: list[Chunk], banned: set[str]) -> None:
    """The gate. Raises ``IndexRejected`` with the reason."""
    have = [c.id for c in index.chunks()]
    want = [c.id for c in wanted]
    if len(set(want)) != len(want):
        dupes = sorted({i for i in want if want.count(i) > 1})[:5]
        raise IndexRejected(f"duplicate chunk ids: {dupes}")
    if set(have) != set(want):
        raise IndexRejected(f"index holds {len(have)} chunks, expected {len(want)}; "
                            f"missing {sorted(set(want) - set(have))[:3]}, "
                            f"extra {sorted(set(have) - set(want))[:3]}")
    leaked = sorted(set(have) & banned)
    if leaked:
        raise IndexRejected(f"quarantined chunks in the index: {leaked[:5]}")


def rebuild(store: Store, *, db: str | Path | None, embedder: Any,
            workdir: str | Path | None = None, tries: int = TRIES) -> dict[str, Any]:
    """Make the published index hold exactly the wanted chunks. Returns what it did."""
    from agentic_reporting.doc_index import DocIndex
    t0 = time.perf_counter()
    last: dict[str, Any] = {}
    for attempt in range(1, tries + 1):
        wanted, per_doc, banned = wanted_chunks(store, db)
        wanted = [c for c in wanted if c.id not in banned]
        current = store.get_with_tag(INDEX_KEY)
        with tempfile.TemporaryDirectory(dir=workdir, prefix="index-",
                                         ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "docs_index.sqlite"
            if current is not None:
                path.write_bytes(current[0])
            index = DocIndex(path, embedder)
            try:
                stats = index.sync(wanted)
                verify(index, wanted, banned)
            finally:
                index.close()
            data = path.read_bytes()
        last = {**stats, "chunks": len(wanted), "documents": per_doc, "attempt": attempt,
                "bytes": len(data), "seconds": round(time.perf_counter() - t0, 2)}
        if store.put_if(INDEX_KEY, data, SQLITE, tag=current[1] if current else None):
            put_json(store, MANIFEST_KEY, {
                "chunks": len(wanted), "documents": per_doc, "embed_model": stats["embed_model"],
                "own_sources": len(wanted) - sum(per_doc.values()), "bytes": len(data),
                "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
            return last
    raise IndexBusy(f"the index was replaced by other runs {tries} times; last: {json.dumps(last)}")
