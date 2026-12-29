"""Files and texts that a person took out for good (``removal.py``, ADR-0048).

    texts = {"doc:x:p1:t1@<sha256>": text_key("This helmet passed every test.")}      # name -> key
    block(store, sha, texts, by="Asha", why="false")
    unblock(store, texts, by="Ravi", why="a true sentence")
    is_blocked(store, sha)                         # may this file come in?
    text_key(chunk.text) in blocked_texts(store)   # may this text be stored?

One small file per taken-out upload: ``blocked/<sha>.json`` with the hashes of its bad texts and the history.
**A text is compared by its letters, digits and signs alone.** Its title and page, capitals, spaces, line
ends, punctuation and characters that nobody sees do not count: they change when a PDF is saved again. A
changed word is a new text, and only the two checks look at that one. **A look-alike letter is a changed
word too** (a Cyrillic "i" in "This").
"""

from __future__ import annotations

import hashlib
import re
import time
import unicodedata
from typing import Any

from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.ingest.model import Quarantined
from agentic_reporting.data.ingest.workspace import Store, blocked_key, get_json, put_json

TAKEN_OUT = "this text was taken out for good by a person, with an earlier file"
_NUMBER = re.compile(r"(\d+(?:[.,]\d+)*)")
# Drawn as nothing, though Unicode does not call them format characters: fillers, joiners, selectors.
_DRAWN_AS_NOTHING = {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0,
                     *range(0x180B, 0x1810), *range(0xFE00, 0xFE10), *range(0xE0000, 0xE1000)}


def is_invisible(character: str) -> bool:
    """A character that a page does not show: zero-width marks, soft hyphens, controls, selectors."""
    kind = unicodedata.category(character)
    return (kind == "Cf" or (kind == "Cc" and not character.isspace())
            or ord(character) in _DRAWN_AS_NOTHING)


def text_key(text: str) -> str:
    """The hash of a text's letters, digits and signs. Numbers stay apart: 1.50 is not 150."""
    seen = "".join(c for c in text if not is_invisible(c))
    pieces = _NUMBER.split(unicodedata.normalize("NFKC", seen).casefold())
    words = [piece if place % 2 else "".join(c for c in piece if unicodedata.category(c)[0] in "LMNS")
             for place, piece in enumerate(pieces)]
    content = " ".join(word for word in words if word) or " ".join(text.split())
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def is_blocked(store: Store, sha: str | None) -> bool:
    return bool(sha) and store.exists(blocked_key(str(sha)))


def blocked_texts(store: Store) -> set[str]:
    """The keys of every text that is blocked, from every upload."""
    notes = [get_json(store, key) or {} for key in store.keys("blocked/")]
    return {text for note in notes for text in note.get("texts") or []}


def quarantined(chunk: Chunk) -> Quarantined:
    return Quarantined(id=chunk.id, reason="taken_out", detail=TAKEN_OUT, title=chunk.title,
                       meta=dict(chunk.meta))


def _note(action: str, by: str, why: str, texts: list[str]) -> dict[str, Any]:
    return {"action": action, "by": by, "why": why, "texts": texts,
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


def block(store: Store, sha: str, texts: dict[str, str], *, by: str, why: str) -> None:
    """Block the file and these texts (name -> key), in one write. A second time adds."""
    known: dict[str, Any] = get_json(store, blocked_key(sha)) or {"sha": sha, "texts": [], "history": []}
    if set(texts.values()) <= set(known["texts"]) and known.get("history"):
        return
    history = [*known.get("history", []), _note("block", by, why, sorted(texts))]
    put_json(store, blocked_key(sha), {**known, "texts": sorted({*known["texts"], *texts.values()}),
                                       "history": history})


def unblock(store: Store, texts: dict[str, str], *, by: str, why: str) -> None:
    """Free these texts (name -> key), whatever file they were blocked with. The files stay blocked."""
    for key in store.keys("blocked/"):
        known = get_json(store, key) or {}
        freed = set(texts.values()) & set(known.get("texts") or [])
        if freed:
            names = sorted(name for name, text in texts.items() if text in freed)
            history = [*known.get("history", []), _note("unblock", by, why, names)]
            put_json(store, key, {**known, "texts": sorted(set(known["texts"]) - freed), "history": history})
