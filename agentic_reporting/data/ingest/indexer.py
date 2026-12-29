"""Layer 6, index: make the document index hold exactly what a document's chunk file says.

    stats = publish(store, index, "price-list")

**Whose rows.** The index the chat searches (``doc_index``) is made of parts. Each uploaded document is
one part, and only its own runs write it. Two documents that land together cannot undo each other.

**The file decides.** ``chunks/<doc>.jsonl`` says what the index must hold for the document; no file
means nothing. After writing, the file is read again. If a newer run has replaced it in the meantime,
the work is done again with the new one, so the last file written wins whatever order the runs end in.

**Only what changed is embedded** (``DocIndex.sync``): a chunk whose text is already there keeps its vector.

**A gate on both sides.** Before writing: no quarantined chunk, no id twice, and every chunk says who
may read it. After writing: the part is read back and must hold exactly the wanted chunks, text and
stamps; if it does not, another run was writing too, and the work is done again.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from agentic_reporting.data.doc_search import stamp_of
from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.ingest.workspace import (
    Store,
    chunks_key,
    get_chunks,
    get_quarantine,
    quarantine_key,
)

TRIES = 4


class IndexRejected(RuntimeError):
    """The chunks failed the check before writing. Nothing was written."""


class IndexBusy(RuntimeError):
    """Other runs of the same document kept writing. Retried by the state machine."""


def part_of(doc_id: str) -> str:
    """The name of a document's part of the index."""
    return f"doc:{doc_id}"


def names_readers(chunk: Chunk) -> bool:
    """True when the chunk says who may read it: a list of group names, not empty. An upload without
    one is refused; in the index, a chunk with no list would be open to everybody."""
    readers = chunk.meta.get("readers")
    return isinstance(readers, list) and bool(readers) and all(isinstance(r, str) and r for r in readers)


def check_wanted(wanted: list[Chunk], banned: set[str]) -> None:
    """The gate before writing. Raises ``IndexRejected`` with the reason."""
    twice = sorted(chunk_id for chunk_id, count in Counter(c.id for c in wanted).items() if count > 1)
    if twice:
        raise IndexRejected(f"duplicate chunk ids: {twice[:5]}")
    leaked = sorted({chunk.id for chunk in wanted} & banned)
    if leaked:
        raise IndexRejected(f"quarantined chunks among the ones to index: {leaked[:5]}")
    unnamed = [chunk.id for chunk in wanted if not names_readers(chunk)]
    if unnamed:
        raise IndexRejected(f"chunks that do not say who may read them: {unnamed[:5]}")


def same(held: list[Chunk], wanted: list[Chunk]) -> bool:
    """The gate after writing: the same ids, texts and stamps."""
    def content(chunks: list[Chunk]) -> set[tuple[str, str, str]]:
        return {(chunk.id, chunk.hash, stamp_of(chunk)) for chunk in chunks}
    return content(held) == content(wanted)


def publish(store: Store, index: Any, doc_id: str, tries: int = TRIES) -> dict[str, Any]:
    """Bring the document's part of the index in step with its chunk file. Returns what it did."""
    key = chunks_key(doc_id)
    for attempt in range(1, tries + 1):
        before = store.get(key)
        wanted = get_chunks(store, key)
        check_wanted(wanted, {q.id for q in get_quarantine(store, quarantine_key(doc_id))})
        stats = index.sync(wanted, part=part_of(doc_id))
        if same(index.chunks(part_of(doc_id)), wanted) and store.get(key) == before:
            return {**stats, "chunks": len(wanted), "attempt": attempt}
    raise IndexBusy(f"{doc_id}: other runs changed it {tries} times while it was being indexed")
