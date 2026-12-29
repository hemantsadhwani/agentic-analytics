"""Swap a document's checked version into the index, or put the old one back.

    stats = swap_in(store, index, Swap("price-list", sha))      # None: the file was taken out meanwhile

The version's files (``STAGED``, in its work folder) become the document's published files, and the index
follows them (``indexer.publish``). When the index fails, the files that were there before come back.

**A live document is never replaced with nothing** (``NothingToPublish``): not by a newer upload whose texts
are all held or that has none, and not by a person's decision. **One case is another one:** the file that is
live is read again, and today's checks hold all of it. Then it is not a good version any more: its texts leave
the index, and ``NothingToPublish`` still calls a person. ``emptied.json`` in the work folder remembers it, so
a second try of the step gives the same answer.

**What a person takes out while this runs never stays** (ADR-0048). The removal first blocks the file and the
texts and then cleans what is published. So here the blocks are looked at after every write: either the
removal sees our write, or we see its block. When that leaves nothing live, ``last_good`` is asked to bring
the last good version back.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.ingest import indexer
from agentic_reporting.data.ingest.blocked import blocked_texts, is_blocked, quarantined, text_key
from agentic_reporting.data.ingest.model import Rejected
from agentic_reporting.data.ingest.workspace import (
    JSONL,
    Store,
    chunks_key,
    get_chunks,
    get_quarantine,
    graph_key,
    put_chunks,
    put_json,
    put_quarantine,
    quarantine_key,
    work_key,
)

NOTHING_LEFT = ("nothing of this version may be shown, so the live version stays. "
                "To remove a live text, take its file out: take-out --sha")
ALL_HELD_TODAY = ("this is the file that was live, and today's checks hold all of its texts, so they left "
                  "the index. Look at them (held), then release what is harmless or upload a corrected file")
STAGED = ("kept.jsonl", "quarantine.jsonl", "graph.jsonl")     # check's output, in the work folder


class NothingToPublish(Rejected):
    """The checked version has no text to show, and something is or was live. A person should know today: the
    run ends in Failed, so the alarm rings."""


@dataclass(frozen=True)
class Swap:
    """Which version goes in. ``by_person``: a decision asks for it, not an upload. ``last_good``: called when
    a take-out left nothing live."""
    doc_id: str
    sha: str
    by_person: bool = False
    last_good: Callable[[], Any] = lambda: None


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


# --- texts that were taken out -------------------------------------------------------------------------

def drop_blocked(store: Store, doc_id: str, blocked: set[str]) -> list[Chunk]:
    """Take blocked texts out of the document's published files, whatever file they came with. The index must
    then follow (``indexer.publish``). The held ones are written first, so a run that dies here can be told.
    The version's own work files follow too, so ``held`` shows the text."""
    chunks = get_chunks(store, chunks_key(doc_id))
    bad = [chunk for chunk in chunks if text_key(chunk.text) in blocked]
    if not bad:
        return []
    ids, sha = {chunk.id for chunk in bad}, live_sha(store, doc_id) or ""
    already = [item for item in get_quarantine(store, quarantine_key(doc_id)) if item.id not in ids]
    put_quarantine(store, quarantine_key(doc_id), [*already, *map(quarantined, bad)])
    links = [line for line in (store.get(graph_key(doc_id)) or b"").decode("utf-8").splitlines()
             if line and json.loads(line)["chunk"] not in ids]
    store.put(graph_key(doc_id), "".join(line + "\n" for line in links).encode("utf-8"), JSONL)
    put_chunks(store, chunks_key(doc_id), [chunk for chunk in chunks if chunk.id not in ids])
    for name, key in zip(STAGED, published_keys(doc_id), strict=True):
        store.put(work_key(doc_id, sha, name), store.get(key) or b"", JSONL)
    return bad


# --- the swap ------------------------------------------------------------------------------------------

def _refuse_nothing(store: Store, index: Any, swap: Swap) -> None:
    """The version has nothing to show. Raises when that would, or did, empty a live document."""
    doc_id, sha = swap.doc_id, swap.sha
    live, mark = live_sha(store, doc_id), work_key(doc_id, sha, "emptied.json")
    if live and (swap.by_person or live != sha):
        raise NothingToPublish(f"{doc_id}: {NOTHING_LEFT}")
    if not swap.by_person and (live or store.exists(mark)):
        put_json(store, mark, {"sha": sha})
        clear(store, doc_id)
        indexer.publish(store, index, doc_id)
        raise NothingToPublish(f"{doc_id}: {ALL_HELD_TODAY}")


def _put_back(store: Store, index: Any, swap: Swap, before: list[bytes | None]) -> None:
    """The files from before. If those are of a file that was taken out in the meantime: the last good
    version instead."""
    doc_id = swap.doc_id
    _write(store, doc_id, before)
    lost = is_blocked(store, live_sha(store, doc_id))
    if lost:
        clear(store, doc_id)
    drop_blocked(store, doc_id, blocked_texts(store))
    with contextlib.suppress(Exception):           # the first error is the one to report
        indexer.publish(store, index, doc_id)
        if lost:
            swap.last_good()


def swap_in(store: Store, index: Any, swap: Swap) -> dict[str, Any] | None:
    """Publish the checked version. Returns what the index did, or None when the file is blocked."""
    doc_id, sha = swap.doc_id, swap.sha
    staged = [store.get(work_key(doc_id, sha, name)) for name in STAGED]
    if staged[0] is None:
        raise RuntimeError(f"{doc_id}: nothing checked; the check step did not finish")
    if not get_chunks(store, work_key(doc_id, sha, STAGED[0])):
        _refuse_nothing(store, index, swap)
    before = [store.get(key) for key in published_keys(doc_id)]
    _write(store, doc_id, [data or b"" for data in staged])
    try:
        stats = indexer.publish(store, index, doc_id)
    except Exception:
        _put_back(store, index, swap, before)
        raise
    if is_blocked(store, sha):
        if live_sha(store, doc_id) == sha:         # else the removal already put another version there
            _put_back(store, index, swap, before)
        return None
    if drop_blocked(store, doc_id, blocked_texts(store)):
        stats = indexer.publish(store, index, doc_id)
    return stats
