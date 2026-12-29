"""A stored text as a person must see it before deciding (ADR-0048).

    words("Write to asha@example.com\\u200b")      # "Write to a***@e***.com<U+200B>"
    all_texts(settings, "price-list", sha)         # every text of a version: name, words, live or held

The words come from the pipeline, not from the page. A page may hide them (white letters, a tiny font, a
layer under a picture), and a picture's words were written by a model. So a person who only opens the PDF may
never see what the assistant would read. Personal data stays masked, and characters that a page does not show
are written out.
"""

from __future__ import annotations

from typing import Any

from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.ingest.blocked import is_invisible
from agentic_reporting.data.ingest.checks import find_pii, mask_pii
from agentic_reporting.data.ingest.workspace import chunks_key, get_chunks, get_quarantine, work_key


def words(text: str) -> str:
    masked = mask_pii(text)
    visible = "".join(c for c in masked if not is_invisible(c))
    if find_pii(visible):                       # an address with a hidden character in it is still one
        return f"{mask_pii(visible)} <hidden characters left out>"
    return "".join(f"<U+{ord(c):04X}>" if is_invisible(c) else c for c in masked)


def name_of(chunk: Chunk) -> str:
    """How a decision names a text."""
    return f"{chunk.id}@{chunk.hash}"


def as_shown(chunk: Chunk) -> dict[str, str]:
    return {"text": name_of(chunk), "title": words(chunk.title), "words": words(chunk.text)}


def version_chunks(s: Any, doc_id: str, sha: str) -> list[Chunk]:
    return get_chunks(s.store, work_key(doc_id, sha, "chunks.jsonl"))


def all_texts(s: Any, doc_id: str, sha: str) -> list[dict[str, str]]:
    """Every text of one version, in reading order: held, live, or neither (``not live``)."""
    live = {name_of(chunk) for chunk in get_chunks(s.store, chunks_key(doc_id))}
    held = {item.id for item in get_quarantine(s.store, work_key(doc_id, sha, "quarantine.jsonl"))}
    return [{**as_shown(chunk), "state": "live" if name_of(chunk) in live
             else "held" if chunk.id in held else "not live"} for chunk in version_chunks(s, doc_id, sha)]
