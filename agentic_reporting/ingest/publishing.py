"""Swap a document's checked version into the index, or put the old one back.

    stats = swap_in(store, index, "price-list", sha)      # None: the file was taken out meanwhile

The version's files (``STAGED``, in its work folder) become the document's published files, and the index
follows them (``indexer.publish``). When the index fails, the files that were there before come back.

**A live document is never replaced with nothing** (``NothingToPublish``): not by an upload whose texts are
all held or that has none, and not by a person's decision.

**A file that a person takes out while this runs never stays** (ADR-0048). The removal first blocks the
hash and then cleans what is published. So here the block is looked at after every write: either the
removal sees our write, or we see its block.
"""

from __future__ import annotations

import contextlib
from typing import Any

from agentic_reporting.ingest import indexer
from agentic_reporting.ingest.blocked import is_blocked
from agentic_reporting.ingest.model import Rejected
from agentic_reporting.ingest.workspace import (
    JSONL,
    Store,
    chunks_key,
    get_chunks,
    graph_key,
    quarantine_key,
    work_key,
)

NOTHING_LEFT = ("nothing of this version may be shown, so the live version stays. "
                "To remove a live text, take its file out: take-out --sha")
STAGED = ("kept.jsonl", "quarantine.jsonl", "graph.jsonl")     # check's output, in the work folder


class NothingToPublish(Rejected):
    """The checked version has no text to show, and something is live. A person should know today: the run
    ends in Failed, so the alarm rings."""


def published_keys(doc_id: str) -> tuple[str, str, str]:
    return chunks_key(doc_id), quarantine_key(doc_id), graph_key(doc_id)


def live_sha(store: Store, doc_id: str) -> str | None:
    """The hash of the file whose texts are published now; None when nothing is."""
    chunks = get_chunks(store, chunks_key(doc_id))
    return chunks[0].meta.get("doc_sha") if chunks else None


def clear(store: Store, doc_id: str) -> None:
    for key in published_keys(doc_id):
        store.delete(key)


def _write(store: Store, doc_id: str, files: list[bytes | None]) -> None:
    for key, data in zip(published_keys(doc_id), files, strict=True):
        if data is None:
            store.delete(key)
        else:
            store.put(key, data, JSONL)


def _put_back(store: Store, index: Any, doc_id: str, before: list[bytes | None]) -> None:
    """The files from before, unless they are of a file that was taken out in the meantime."""
    _write(store, doc_id, before)
    if is_blocked(store, live_sha(store, doc_id)):
        clear(store, doc_id)
    with contextlib.suppress(Exception):           # the first error is the one to report
        indexer.publish(store, index, doc_id)


def swap_in(store: Store, index: Any, doc_id: str, sha: str) -> dict[str, Any] | None:
    """Publish the checked version. Returns what the index did, or None when the file is blocked. Raises
    ``NothingToPublish``, before anything is written, when it would empty a live document."""
    staged = [store.get(work_key(doc_id, sha, name)) for name in STAGED]
    if staged[0] is None:
        raise RuntimeError(f"{doc_id}: nothing checked; the check step did not finish")
    if not get_chunks(store, work_key(doc_id, sha, STAGED[0])) and live_sha(store, doc_id):
        raise NothingToPublish(f"{doc_id}: {NOTHING_LEFT}")
    before = [store.get(key) for key in published_keys(doc_id)]
    _write(store, doc_id, [data or b"" for data in staged])
    try:
        stats = indexer.publish(store, index, doc_id)
    except Exception:
        _put_back(store, index, doc_id, before)
        raise
    if is_blocked(store, sha):
        clear(store, doc_id)
        indexer.publish(store, index, doc_id)
        return None
    return stats
