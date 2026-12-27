"""Check B: everything a document must pass between "chunked" and "indexed" (ADR-0038, ADR-0048).

    reviewed = review(settings, state, chunks)

With document screening off this is ``checks.check`` and nothing else, as before. With it on, three more
things happen, in this order:

1. every text is read by the three checks of ``doc_screen``, also the ones ``checks.check`` already
   holds, so a person who releases a text sees everything that was found in it;
2. a text that a person released (``decisions.py``) passes. A release counts for one text of one file;
3. the prices and sales the document states are compared with our data. One clash holds the whole document
   until its owner accepts it: nothing of it is indexed and the previous version stays.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from agentic_reporting.documents import Chunk
from agentic_reporting.ingest import checks
from agentic_reporting.ingest.model import Quarantined, Rejected
from agentic_reporting.ingest.workspace import Store, check_doc_id, get_json

MAX_TEXTS = 500               # of one document: at about $0.0017 a text, a limit of about $0.85
SHOWN = 20                    # clashes kept in the run's state and the record


@dataclass
class Reviewed:
    kept: list[Chunk]
    held: list[Quarantined]
    clashes: list[dict[str, Any]] = field(default_factory=list)      # not empty: the document waits
    report: dict[str, Any] = field(default_factory=dict)             # empty when screening is off


def decisions_key(doc_id: str) -> str:
    return f"decisions/{check_doc_id(doc_id)}.json"


def decided(store: Store, doc_id: str, sha: str) -> dict[str, Any]:
    """What a person decided about this very file: ``{"texts": {hash: decision}, "document": decision}``."""
    return (get_json(store, decisions_key(doc_id)) or {}).get(sha) or {}


def _said(decision: dict[str, Any] | None, word: str) -> bool:
    return (decision or {}).get("decision") == word


def _add_screen(made: list[Chunk], held: list[Quarantined], verdicts: list[Any]) -> list[Quarantined]:
    """The held texts of both rounds, in reading order. A text held twice keeps both reasons."""
    first = {item.id: item for item in held}
    out = []
    for chunk, verdict in zip(made, verdicts, strict=True):
        item = first.get(chunk.id)
        if verdict and item:
            item = item.model_copy(update={"detail": f"{item.detail}; also {verdict.detail}"})
        elif verdict:
            item = Quarantined(id=chunk.id, reason="injection", detail=verdict.detail, title=chunk.title,
                               meta=dict(chunk.meta))
        if item:
            out.append(item)
    return out


def _clashes(db: Any, chunks: list[Chunk]) -> list[dict[str, Any]]:
    from agentic_reporting.ingest.clash import find_clashes
    from agentic_reporting.ingest.our_numbers import load
    return [clash.to_dict() for clash in find_clashes(chunks, load(db))]


def review(s: Any, state: dict[str, Any], made: list[Chunk]) -> Reviewed:
    """Split a document's chunks into kept and held, and say whether the document must wait."""
    kept, held = checks.check(made)
    if s.screen is None:
        return Reviewed(kept, held)
    if s.db is None:
        raise RuntimeError("document screening is on and there is no sales data to compare with")
    if len(made) > MAX_TEXTS:
        raise Rejected(f"{state['doc_id']}: {len(made)} texts to screen, the limit is {MAX_TEXTS}")
    verdicts, cost = s.screen.held([c.body for c in made], [c.text for c in made])
    held = _add_screen(made, held, verdicts)
    decisions = decided(s.store, state["doc_id"], state["sha"])
    texts = decisions.get("texts") or {}
    released = {c.id for c in made if _said(texts.get(c.hash), "release")}
    held = [item for item in held if item.id not in released]
    waiting = {item.id for item in held}
    kept = [c for c in made if c.id not in waiting]
    clashes = _clashes(s.db, kept)
    accepted = _said(decisions.get("document"), "release")
    by = Counter(name for verdict in verdicts if verdict for name in verdict.verdict.held_by)
    report = {"held_by": dict(by), "released": len(released), "clashes": len(clashes),
              "accepted": accepted, "cost_usd": cost}
    return Reviewed(kept, held, [] if accepted else clashes[:SHOWN], report)
