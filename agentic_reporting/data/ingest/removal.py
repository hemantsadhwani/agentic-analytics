"""Take a poisoned file, or single texts of it, out for good (ADR-0048).

    take_out(settings, {"sha": "<sha256>", "texts": ["doc:x:p1:t1@<sha256>"], "by": "Asha", "why": "planted"})
    unblock(settings, {"doc_id": "care-guide", "texts": [...], "by": "Ravi", "why": "a true sentence"})

Found by its hash in what the index holds, whatever the document is called. In this order, so that a run
that dies halfway is finished by the next one:

1. the file is blocked, and with it the texts a person **names**, or every text with ``all_texts``. Without
   either only the file is blocked: the code cannot know which of its texts are bad. A guess would block
   harmless sentences in every document, or leave the bad one live;
2. the file's texts leave the index, and the last good version of each document comes back;
3. blocked texts leave the index in every other document that shows them, whatever file they came with.

The answer says which texts were blocked, what is live now, and which texts of the bad file still are
(``still_live``: an earlier version had them too).
"""

from __future__ import annotations

from typing import Any

from agentic_reporting.core.clock import iso_now_z as now
from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.ingest import indexer, publishing
from agentic_reporting.data.ingest.blocked import block, blocked_texts, is_blocked, text_key
from agentic_reporting.data.ingest.blocked import unblock as free
from agentic_reporting.data.ingest.model import Rejected
from agentic_reporting.data.ingest.shown import as_shown, name_of, version_chunks
from agentic_reporting.data.ingest.versions import bring_back, good_versions, put_back, unmarked
from agentic_reporting.data.ingest.workspace import (
    chunks_key,
    get_chunks,
    get_json,
    get_quarantine,
    put_json,
    quarantine_key,
    record_key,
    work_key,
)

live_sha = publishing.live_sha
NAME_THE_BAD = ("only the file is blocked, none of its texts: the same words in another file go in again. "
                "List the texts (texts --sha), then name the bad ones: take-out --sha ... --text id@sha256")

NOT_BY_ITSELF = ("no version came back by itself: these are from before screening was switched on, or the "
                 "document was deleted since. If one should be live again, a person says so: put-back")


# --- which texts -----------------------------------------------------------------------------------

def holders(s: Any, sha: str) -> list[str]:
    """Every document that ever had this file."""
    return sorted({key.split("/")[1] for key in s.store.keys("work/") if key.split("/")[2] == sha[:12]})


def texts_of(s: Any, sha: str) -> dict[str, Chunk]:
    """Every text made from this file, by the name a decision uses."""
    return {name_of(chunk): chunk for doc_id in holders(s, sha) for chunk in version_chunks(s, doc_id, sha)}


def pick(texts: dict[str, Chunk], names: list[str]) -> list[Chunk]:
    unknown = sorted(set(names) - set(texts))
    if unknown:
        raise Rejected(f"not in that file: {unknown}. Name a text as it is listed: id@sha256")
    return [texts[name] for name in names]


def _keys(chunks: list[Chunk]) -> dict[str, str]:
    return {name_of(chunk): text_key(chunk.text) for chunk in chunks}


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


def _good_one_back(s: Any, doc_id: str, event: dict[str, Any]) -> str:
    """The newest good version that has something to show today comes back. Returns what became of it."""
    why = f"take-out of {event['sha'][:12]}: {event['why']}"
    live = live_sha(s.store, doc_id)
    status = "removed"
    for sha in [live] if live else [version["sha"] for version in good_versions(s, doc_id)]:
        try:
            status = put_back(s, doc_id, sha, by=event["by"], why=why)["status"]
        except Rejected:                  # it was live and stays so, though today's checks hold all of it
            return "the live version was not touched"
        if live_sha(s.store, doc_id):
            return status
    return status if status in ("removed", "held") else "not published"


def _clean(s: Any, doc_id: str, event: dict[str, Any]) -> dict[str, Any]:
    """One document without the poisoned file: its texts out, then its last good version back."""
    sha = event["sha"]
    record = _mark(s, doc_id, sha)
    if live_sha(s.store, doc_id) in (sha, None):
        publishing.clear(s.store, doc_id)
        indexer.publish(s.store, s.index, doc_id)
    out: dict[str, Any] = {"doc_id": doc_id, "key": record.get("key"),
                           "bad_version": record["removing_version"]}
    if _newer_upload_runs(record, sha):
        out["status"] = "a newer upload is being read"
        if live_sha(s.store, doc_id) is None:             # should that upload fail, this one stays
            bring_back(s, doc_id)
    else:
        out["status"] = _good_one_back(s, doc_id, event)
    if out["status"] == "removed":
        out["may_be_put_back"] = unmarked(s, doc_id)
        if out["may_be_put_back"]:
            out["why_none_came_back"] = NOT_BY_ITSELF
    _unmark(s, doc_id)
    return out


def _drop_everywhere(s: Any) -> list[str]:
    """Blocked texts leave every document that shows them. Also finishes a run that died before the index."""
    blocked, dropped = blocked_texts(s.store), []
    for key in s.store.keys("chunks/"):
        doc_id = key[len("chunks/"):-len(".jsonl")]
        went = publishing.drop_blocked(s.store, doc_id, blocked)
        if went or any(q.reason == "taken_out" for q in get_quarantine(s.store, quarantine_key(doc_id))):
            indexer.publish(s.store, s.index, doc_id)
        if went:
            dropped.append(doc_id)
    return dropped


def _now_live(s: Any, doc_id: str, bad: dict[str, Chunk]) -> dict[str, Any]:
    """What the document shows after all this, and which texts of the bad file are among it."""
    chunks, keys = get_chunks(s.store, chunks_key(doc_id)), set(_keys(list(bad.values())).values())
    still = [as_shown(chunk) for chunk in chunks if text_key(chunk.text) in keys]
    return {"live_now": live_sha(s.store, doc_id), "live_texts": len(chunks),
            **({"still_live": still} if still else {})}


def take_out(s: Any, event: dict[str, Any]) -> dict[str, Any]:
    """Block a file and the texts a person names, and remove what was made from it from the index."""
    sha = str(event.get("sha") or "")
    if len(sha) != 64 or set(sha) - set("0123456789abcdef"):
        raise Rejected("give the file's whole sha256: 64 letters and digits, lower case")
    if not event.get("by") or not event.get("why"):
        raise Rejected("a removal needs who (--by) and why (--why)")
    if event.get("texts") and event.get("all_texts"):
        raise Rejected("name the texts, or say --all-texts, not both")
    made = texts_of(s, sha)
    bad = list(made.values()) if event.get("all_texts") else pick(made, list(event.get("texts") or []))
    if bad or not is_blocked(s.store, sha):
        block(s.store, sha, _keys(bad), by=event["by"], why=event["why"])
    showing = _documents_of(s, sha)
    cleaned = [_clean(s, doc_id, event) for doc_id in showing]
    # The other documents that ever had it: an upload that failed may have left the index behind its files.
    for doc_id in sorted(set(holders(s, sha)) - set(showing)):
        indexer.publish(s.store, s.index, doc_id)
    cleaned += [{"doc_id": doc_id, "status": "blocked texts left"}
                for doc_id in _drop_everywhere(s) if doc_id not in showing]
    return {"sha": sha, "status": "blocked", "blocked_texts": [as_shown(chunk) for chunk in bad],
            **({} if bad else {"note": NAME_THE_BAD}),
            "documents": [{**document, **_now_live(s, document["doc_id"], made)} for document in cleaned]}


def unblock(s: Any, chunks: list[Chunk], *, by: str, why: str) -> list[dict[str, str]]:
    """Free texts that a take-out blocked. Works with screening on and off."""
    if not by or not why:
        raise Rejected("an unblock needs who (--by) and why (--why)")
    keys, blocked = _keys(chunks), blocked_texts(s.store)
    free_already = sorted(name for name, key in keys.items() if key not in blocked)
    if not keys or free_already:
        raise Rejected(f"not blocked: {free_already or 'name at least one text'}")
    free(s.store, keys, by=by, why=why)
    return [as_shown(chunk) for chunk in chunks]
