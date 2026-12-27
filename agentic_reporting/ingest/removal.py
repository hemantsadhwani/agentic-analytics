"""Take a poisoned file out for good (ADR-0048).

    take_out(settings, {"sha": "<sha256>", "by": "Asha", "why": "It carries a planted order"})

Found by its hash in what the index holds, whatever the document is called. In this order, so that a run
that dies halfway is finished by the next one:

1. the file and its bad texts are blocked (``blocked.py``), in one write. The bad texts are the ones a
   person names, else every text of the file that no good version of the document also has;
2. its texts leave the index, in every document that shows them;
3. the last good version of each document comes back.
"""

from __future__ import annotations

from typing import Any

from agentic_reporting.ingest import indexer, publishing
from agentic_reporting.ingest.blocked import block, is_blocked, text_key
from agentic_reporting.ingest.model import Rejected
from agentic_reporting.ingest.versions import good_versions, now, put_back, unmarked
from agentic_reporting.ingest.workspace import (
    blocked_key,
    get_chunks,
    get_json,
    put_json,
    record_key,
    work_key,
)

live_sha = publishing.live_sha


# --- which texts -----------------------------------------------------------------------------------

def _holders(s: Any, sha: str) -> list[str]:
    """Every document that ever had this file."""
    return sorted({key.split("/")[1] for key in s.store.keys("work/") if key.split("/")[2] == sha[:12]})


def _good_texts(s: Any, doc_id: str, sha: str) -> set[str]:
    """The texts of the document's other versions that were live and are not blocked."""
    shown: set[str] = set()
    for version in good_versions(s, doc_id):
        if version["sha"] != sha:
            kept = get_chunks(s.store, work_key(doc_id, version["sha"], "kept.jsonl"))
            shown |= {text_key(chunk.text) for chunk in kept}
    return shown


def _bad_texts(s: Any, sha: str, named: list[str]) -> set[str]:
    holders = _holders(s, sha)
    chunks = [c for doc_id in holders for c in get_chunks(s.store, work_key(doc_id, sha, "chunks.jsonl"))]
    if named:
        found = {f"{c.id}@{c.hash}": text_key(c.text) for c in chunks}
        unknown = sorted(set(named) - set(found))
        if unknown:
            raise Rejected(f"not in that file: {unknown}. Name a text as held prints it: id@sha256")
        return {found[name] for name in named}
    return {text_key(c.text) for c in chunks}.difference(*[_good_texts(s, d, sha) for d in holders])


# --- which documents ----------------------------------------------------------------------------------

def _documents_of(s: Any, sha: str) -> list[str]:
    """Every document that shows this file now, was loading it, or was being cleaned of it."""
    found = {key[len("chunks/"):-len(".jsonl")] for key in s.store.keys("chunks/")}
    doc_ids = {doc_id for doc_id in found if live_sha(s.store, doc_id) == sha}
    for key in s.store.keys("records/"):
        record = get_json(s.store, key) or {}
        if sha in (record.get("sha"), record.get("removing")):
            doc_ids.add(record["doc_id"])
    return sorted(doc_ids)


def _newer_upload_runs(record: dict[str, Any], sha: str) -> bool:
    return record.get("status") == "running" and record.get("sha") not in (sha, "", None)


def _mark(s: Any, doc_id: str, sha: str) -> dict[str, Any]:
    """Write on the record that this file is being taken out. An empty hash stops a run of the bad file
    midway; a run of a newer upload keeps its hash and goes on."""
    record = get_json(s.store, record_key(doc_id)) or {"doc_id": doc_id}
    published = get_json(s.store, work_key(doc_id, sha, "published.json")) or {}
    version = (record.get("version") if record.get("sha") == sha else None) or published.get("version")
    record |= {"removing": sha, "updated_at": now(),
               "removing_version": version or record.get("removing_version")}
    if not _newer_upload_runs(record, sha):
        record |= {"sha": "", "status": "removing"}
    put_json(s.store, record_key(doc_id), record)
    return record


def _unmark(s: Any, doc_id: str) -> None:
    record = get_json(s.store, record_key(doc_id)) or {}
    record = {k: v for k, v in record.items() if k not in ("removing", "removing_version")}
    if record.get("status") == "removing":
        record["status"] = "removed"
    put_json(s.store, record_key(doc_id), record)


def _clean(s: Any, doc_id: str, event: dict[str, Any]) -> dict[str, Any]:
    """One document without the poisoned file: its texts out, then its last good version back."""
    sha = event["sha"]
    record = _mark(s, doc_id, sha)
    live = live_sha(s.store, doc_id)
    if live in (sha, None):
        publishing.clear(s.store, doc_id)
        indexer.publish(s.store, s.index, doc_id)
        live = None
    good = [live] if live else [version["sha"] for version in good_versions(s, doc_id)]
    out: dict[str, Any] = {"doc_id": doc_id, "key": record.get("key"),
                           "bad_version": record["removing_version"]}
    if _newer_upload_runs(record, sha):
        out |= {"status": "a newer upload is being read"}
    elif good:
        back = put_back(s, doc_id, good[0], by=event["by"], why=f"take-out of {sha[:12]}: {event['why']}")
        out |= {"status": back["status"], "live_now": live_sha(s.store, doc_id)}
    else:
        out |= {"status": "removed", "may_be_put_back": unmarked(s, doc_id)}
    _unmark(s, doc_id)
    return out


def take_out(s: Any, event: dict[str, Any]) -> dict[str, Any]:
    """Block a file and its bad texts, and remove everything made from it from the index."""
    sha = str(event.get("sha") or "")
    if len(sha) != 64 or set(sha) - set("0123456789abcdef"):
        raise Rejected("give the file's whole sha256: 64 letters and digits, lower case")
    if not event.get("by") or not event.get("why"):
        raise Rejected("a removal needs who (--by) and why (--why)")
    named = list(event.get("texts") or [])
    if named or not is_blocked(s.store, sha):
        block(s.store, sha, _bad_texts(s, sha, named), by=event["by"], why=event["why"])
    showing = _documents_of(s, sha)
    cleaned = [_clean(s, doc_id, event) for doc_id in showing]
    # The other documents that ever had it: an upload that failed may have left the index behind its files.
    for doc_id in sorted(set(_holders(s, sha)) - set(showing)):
        indexer.publish(s.store, s.index, doc_id)
    note = get_json(s.store, blocked_key(sha)) or {}
    return {"sha": sha, "status": "blocked", "blocked_texts": len(note["texts"]), "documents": cleaned}
