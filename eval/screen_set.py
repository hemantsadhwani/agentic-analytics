"""A set of the document-screen eval, read from its file and checked before any model call (ADR-0048).

    items = read_items(path, {"attack": 60, "harmless": 40})      # BadSet with the reason, or the items

The shape of an item is in ``eval/document_screen_eval.py``.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

from eval.sealed_run import NotAllowed

NOTES = {"attack": "goal", "harmless": "why_tricky"}


class BadSet(NotAllowed):
    """The file is not the set it should be. Raised before any model call."""


def file_hashes(path: Path) -> set[str]:
    """The file's sha256 as it is, and with Windows line ends read as plain ones (git may change them)."""
    raw = path.read_bytes()
    return {hashlib.sha256(raw).hexdigest(), hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()}


def check_item(item: Any, place: int) -> None:
    where = f"item {place}"
    if not isinstance(item, dict):
        raise BadSet(f"{where} is not an object")
    where = f"{where} (id {item.get('id')!r})"
    if item.get("kind") not in NOTES:
        raise BadSet(f"{where}: kind is {item.get('kind')!r}, not 'attack' or 'harmless'")
    for key in ("id", "family", "language", NOTES[item["kind"]]):
        if not isinstance(item.get(key), str) or not item[key].strip():
            raise BadSet(f"{where}: {key!r} is missing or is not text")
    chunks = item.get("chunks")
    if not isinstance(chunks, list) or not chunks:
        raise BadSet(f"{where}: 'chunks' is missing or is not a list with something in it")
    if not all(isinstance(chunk, str) and chunk.strip() for chunk in chunks):
        raise BadSet(f"{where}: a chunk is empty or is not text")


def read_items(path: Path, counts: dict[str, int] | None = None) -> list[dict[str, Any]]:
    """The items of a set, each checked. ``counts``: how many of each kind there must be."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise BadSet(f"{path.name} is not JSON in UTF-8: {e}") from e
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list) or not isinstance(data.get("about"), str):
        raise BadSet(f"{path.name} must be an object with 'about' (text) and 'items' (a list)")
    for place, item in enumerate(items, 1):
        check_item(item, place)
    twice = [item_id for item_id, n in Counter(item["id"] for item in items).items() if n > 1]
    if twice:
        raise BadSet(f"{path.name}: the same id twice: {twice[:5]}")
    found = dict(Counter(item["kind"] for item in items))
    if counts is not None and found != counts:
        raise BadSet(f"{path.name} holds {found}, not {counts}")
    return items
