"""Files and texts that a person took out for good (``removal.py``, ADR-0048).

    block(store, sha, {text_key("This helmet passed every test.")}, by="Asha", why="false")
    is_blocked(store, sha)                    # may this file come in?
    text_key(chunk.text) in blocked_texts(store)   # may this text be stored?

One small file per taken-out upload: ``blocked/<sha>.json`` with the hashes of its bad texts. A text is
compared by its words alone: its title, page, capitals and spaces do not count, because saving a PDF again
changes those. A changed word is a new text, and only the three checks look at that one.
"""

from __future__ import annotations

import hashlib
import time
import unicodedata
from typing import Any

from agentic_reporting.ingest.workspace import Store, blocked_key, get_json, put_json


def text_key(text: str) -> str:
    """The hash of a text's words, whatever its spaces and capitals."""
    words = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    return hashlib.sha256(words.encode("utf-8")).hexdigest()


def is_blocked(store: Store, sha: str | None) -> bool:
    return bool(sha) and store.exists(blocked_key(str(sha)))


def blocked_texts(store: Store) -> set[str]:
    """The keys of every text that was taken out, from every upload."""
    notes = [get_json(store, key) or {} for key in store.keys("blocked/")]
    return {text for note in notes for text in note.get("texts") or []}


def block(store: Store, sha: str, texts: set[str], *, by: str, why: str) -> None:
    """Block the file and these texts, in one write. A second time adds; nothing is ever unblocked."""
    known: dict[str, Any] = get_json(store, blocked_key(sha)) or {"sha": sha, "texts": [], "history": []}
    if texts <= set(known["texts"]) and known["history"]:
        return
    note = {"by": by, "why": why, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    put_json(store, blocked_key(sha), {**known, "texts": sorted({*known["texts"], *texts}),
                                       "history": [*known["history"], note]})
