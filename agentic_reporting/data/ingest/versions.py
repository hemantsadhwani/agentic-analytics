"""The versions of a document that are kept, and how one is made the live one again (ADR-0048).

    good_versions(settings, "price-list")            # were live and are not blocked, newest first
    put_back(settings, "price-list", version, by="Asha", why="the new list is wrong")

A version is never put back as it was: today's rules read it first (verdicts already paid for are kept).
**A decision never replaces a live document with an empty one** (``run_again``).

``bring_back`` is for the pipeline itself: a take-out met a newer upload, and nothing would stay live.
"""

from __future__ import annotations

import time
from typing import Any

from agentic_reporting.data.ingest import screening, steps
from agentic_reporting.data.ingest.blocked import is_blocked
from agentic_reporting.data.ingest.model import Rejected, sha256
from agentic_reporting.data.ingest.publishing import NOTHING_LEFT, NothingToPublish, live_sha
from agentic_reporting.data.ingest.workspace import (
    blocked_key,
    check_doc_id,
    get_chunks,
    get_json,
    put_json,
    record_key,
)


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def keep_in_history(s: Any, doc_id: str, sha: str, notes: list[dict[str, Any]],
                    **changes: Any) -> None:
    """Add to what people decided about one file; ``changes`` are the decisions that count from now on."""
    everything = get_json(s.store, screening.decisions_key(doc_id)) or {}
    mine = everything.get(sha) or {}
    everything[sha] = {**mine, **changes, "history": [*mine.get("history", []), *notes]}
    put_json(s.store, screening.decisions_key(doc_id), everything)


def run_again(s: Any, record: dict[str, Any], *, beside: bool = False) -> dict[str, Any]:
    """The last two steps once more, on the work that is already there. The verdicts are kept, so no text
    is paid for twice. Nothing left to show while something is live: status ``not published``.
    ``beside``: the document's record belongs to a newer upload and stays as it is."""
    state = {key: record.get(key) for key in ("doc_id", "sha", "key", "readers", "version")}
    state |= {key: record.get(key) or {} for key in ("parse", "describe")}
    state |= {"by_person": True, "beside": beside}
    checked = steps.check(s, state)
    try:
        return steps.index(s, checked)
    except NothingToPublish:
        return {**checked, "status": "not published", "note": NOTHING_LEFT}


def good_versions(s: Any, doc_id: str) -> list[dict[str, Any]]:
    """The versions of a document that were live and are not blocked, newest first."""
    marks = [get_json(s.store, key) or {} for key in s.store.keys(f"work/{doc_id}/")
             if key.endswith("/published.json")]
    alive = [m for m in marks if m.get("sha") and not s.store.exists(blocked_key(m["sha"]))]
    return sorted(alive, key=lambda mark: mark["at"], reverse=True)


def unmarked(s: Any, doc_id: str) -> list[str]:
    """Checked versions that nothing marks as good: from before screening was switched on, or of a document
    that was deleted since. Never a file that was taken out."""
    folders = {key.split("/")[2] for key in s.store.keys(f"work/{doc_id}/") if key.endswith("/kept.jsonl")}
    blocked = {key[len("blocked/"):][:12] for key in s.store.keys("blocked/")}
    return sorted(f for f in folders - blocked if not s.store.exists(f"work/{doc_id}/{f}/published.json"))


def forget_good_versions(s: Any, doc_id: str) -> None:
    """The document was deleted: no version of it may come back by itself. A person can still put one back."""
    for key in s.store.keys(f"work/{doc_id}/"):
        if key.endswith("/published.json"):
            s.store.delete(key)


def _record_of(s: Any, doc_id: str, version: str) -> dict[str, Any]:
    """What a run needs to know about a kept version."""
    folder = f"work/{check_doc_id(doc_id)}/{version[:12]}"
    source = s.store.get(f"{folder}/source.pdf")
    made = get_chunks(s.store, f"{folder}/chunks.jsonl")
    if source is None or not made:
        raise Rejected(f"{doc_id}: no version {version[:12]} is kept")
    sha = sha256(source)
    if is_blocked(s.store, sha):
        raise Rejected(f"{doc_id}: version {version[:12]} is blocked")
    mark = get_json(s.store, f"{folder}/published.json") or {}
    return {"doc_id": doc_id, "sha": sha, "key": mark.get("key"), "readers": made[0].meta["readers"],
            "parser": made[0].meta.get("parser"), "pipeline": s.pipeline, "version": mark.get("version")}


def bring_back(s: Any, doc_id: str) -> str | None:
    """The newest good version that has something to show today, live again beside a newer upload. Returns
    its hash, or None."""
    for version in good_versions(s, doc_id):
        run_again(s, _record_of(s, doc_id, version["sha"]), beside=True)
        live = live_sha(s.store, doc_id)
        if live:
            keep_in_history(s, doc_id, live, [{"action": "put-back", "by": "the pipeline", "at": now(),
                                               "why": "a take-out left nothing live"}])
            return live
    return None


def put_back(s: Any, doc_id: str, version: str, *, by: str, why: str) -> dict[str, Any]:
    """Make an earlier version the live one: screened by today's rules, then published."""
    if not by or not why:
        raise Rejected("a put-back needs who (--by) and why (--why)")
    record = _record_of(s, doc_id, version)
    sha, old = record["sha"], get_json(s.store, record_key(doc_id)) or {}
    record |= {"key": record["key"] or old.get("key"), "status": "putting back", "put_back_at": now(),
               **{key: old[key] for key in ("removing", "removing_version") if key in old}}
    keep_in_history(s, doc_id, sha, [{"action": "put-back", "by": by, "why": why, "at": now()}])
    put_json(s.store, record_key(doc_id), record)
    out = run_again(s, record)
    if out["status"] == "not published":
        put_json(s.store, record_key(doc_id), old)
        raise Rejected(f"{doc_id}: {NOTHING_LEFT}")
    return {"doc_id": doc_id, "sha": sha, "status": out["status"], "clashes": out.get("clashes")}
