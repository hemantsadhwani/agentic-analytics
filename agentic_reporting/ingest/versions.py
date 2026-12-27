"""The versions of a document that are kept, and how one is made the live one again (ADR-0048).

    good_versions(settings, "price-list")            # were live and are not blocked, newest first
    put_back(settings, "price-list", version, by="Asha", why="the new list is wrong")

A version is never put back as it was: today's rules read it first (verdicts already paid for are kept).
**A decision never replaces a live document with an empty one** (``run_again``).
"""

from __future__ import annotations

import time
from typing import Any

from agentic_reporting.ingest import screening, steps
from agentic_reporting.ingest.blocked import is_blocked
from agentic_reporting.ingest.model import Rejected, sha256
from agentic_reporting.ingest.workspace import (
    blocked_key,
    check_doc_id,
    chunks_key,
    get_chunks,
    get_json,
    put_json,
    record_key,
)

NOTHING_LEFT = ("nothing of this version may be shown, so the live version stays. "
                "To remove a live text, take its file out: take-out --sha")


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def keep_in_history(s: Any, doc_id: str, sha: str, notes: list[dict[str, Any]],
                    **changes: Any) -> None:
    """Add to what people decided about one file; ``changes`` are the decisions that count from now on."""
    everything = get_json(s.store, screening.decisions_key(doc_id)) or {}
    mine = everything.get(sha) or {}
    everything[sha] = {**mine, **changes, "history": [*mine.get("history", []), *notes]}
    put_json(s.store, screening.decisions_key(doc_id), everything)


def run_again(s: Any, record: dict[str, Any]) -> dict[str, Any]:
    """The last two steps once more, on the work that is already there. The verdicts are kept, so no text
    is paid for twice. Nothing left to show while something is live: status ``not published``."""
    state = {key: record.get(key) for key in ("doc_id", "sha", "key", "readers", "version")}
    state |= {key: record.get(key) or {} for key in ("parse", "describe")}
    checked = steps.check(s, state)
    empty = "check" in checked and not checked["check"]["kept"] and checked.get("status") != "held"
    if empty and get_chunks(s.store, chunks_key(record["doc_id"])):
        return {**checked, "status": "not published", "note": NOTHING_LEFT}
    return steps.index(s, checked)


def good_versions(s: Any, doc_id: str) -> list[dict[str, Any]]:
    """The versions of a document that were live and are not blocked, newest first."""
    marks = [get_json(s.store, key) or {} for key in s.store.keys(f"work/{doc_id}/")
             if key.endswith("/published.json")]
    alive = [m for m in marks if m.get("sha") and not s.store.exists(blocked_key(m["sha"]))]
    return sorted(alive, key=lambda mark: mark["at"], reverse=True)


def unmarked(s: Any, doc_id: str) -> list[str]:
    """Checked versions from before screening was switched on: nothing says whether they were live."""
    folders = {key.split("/")[2] for key in s.store.keys(f"work/{doc_id}/") if key.endswith("/kept.jsonl")}
    return sorted(f for f in folders if not s.store.exists(f"work/{doc_id}/{f}/published.json"))


def put_back(s: Any, doc_id: str, version: str, *, by: str, why: str) -> dict[str, Any]:
    """Make an earlier version the live one: screened by today's rules, then published."""
    if not by or not why:
        raise Rejected("a put-back needs who (--by) and why (--why)")
    folder = f"work/{check_doc_id(doc_id)}/{version[:12]}"
    source = s.store.get(f"{folder}/source.pdf")
    made = get_chunks(s.store, f"{folder}/chunks.jsonl")
    if source is None or not made:
        raise Rejected(f"{doc_id}: no version {version[:12]} is kept")
    sha = sha256(source)
    if is_blocked(s.store, sha):
        raise Rejected(f"{doc_id}: version {version[:12]} is blocked")
    mark = get_json(s.store, f"{folder}/published.json") or {}
    old = get_json(s.store, record_key(doc_id)) or {}
    record = {"doc_id": doc_id, "sha": sha, "key": mark.get("key") or old.get("key"),
              "readers": made[0].meta["readers"], "status": "putting back", "put_back_at": now(),
              "parser": made[0].meta.get("parser"), "pipeline": s.pipeline, "version": mark.get("version"),
              **{key: old[key] for key in ("removing", "removing_version") if key in old}}
    keep_in_history(s, doc_id, sha, [{"action": "put-back", "by": by, "why": why, "at": now()}])
    put_json(s.store, record_key(doc_id), record)
    out = run_again(s, record)
    if out["status"] == "not published":
        put_json(s.store, record_key(doc_id), old)
        raise Rejected(f"{doc_id}: {NOTHING_LEFT}")
    return {"doc_id": doc_id, "sha": sha, "status": out["status"], "clashes": out.get("clashes")}
