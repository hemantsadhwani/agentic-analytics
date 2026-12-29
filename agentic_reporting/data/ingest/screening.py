"""Check B: everything a document must pass between "chunked" and "indexed" (ADR-0038, ADR-0048).

    reviewed = review(settings, state, chunks)

With document screening off this is ``checks.check`` as before, plus one thing: a text that a person took
out for good stays out (``blocked.py``). With screening on, in this order:

1. every text is read by the two checks of ``doc_screen``, and the PDF is looked at for letters that a page
   does not show (``hidden.py``). Texts that another rule already holds are read too, so a person who
   releases a text sees everything that was found in it. **The code patterns of ``checks.py`` hold nothing
   here**: they stopped no attack that the model missed, and they held harmless texts (ADR-0048). The
   report counts the texts they would have held;
2. a text that a person released (``decisions.py``) passes. A release counts for one text of one file;
3. two neighbours that are both about to be stored are read together, headings included. This comes after
   the releases, so a released half of an order still meets its other half. When the two together are
   held, the half that a person released waits again, now with this reason; the other half stays in. If
   neither was released, both wait;
4. the prices and sales the document states, also in held texts, are compared with our data. A clash that
   its owner has not accepted holds the whole document: nothing of it is indexed, the live version stays.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.ingest import checks, hidden
from agentic_reporting.data.ingest.blocked import TAKEN_OUT, blocked_texts, text_key
from agentic_reporting.data.ingest.doc_screen import Held, Verdict
from agentic_reporting.data.ingest.model import Quarantined, Rejected
from agentic_reporting.data.ingest.screen_question import join, neighbours, text_hash
from agentic_reporting.data.ingest.workspace import Store, check_doc_id, get_json, put_json, work_key

MAX_TEXTS = 500               # of one document
SHOWN = 20                    # clashes kept in the run's state and the record; clashes.json has them all


@dataclass
class Reviewed:
    kept: list[Chunk]
    held: list[Quarantined]
    clashes: list[dict[str, Any]] = field(default_factory=list)      # not empty: the document waits
    report: dict[str, Any] = field(default_factory=dict)             # empty when screening is off


@dataclass
class Findings:
    """Why each text is held, by its place in the document. The first reason names it; all are told."""
    chunks: list[Chunk]
    items: dict[int, Quarantined] = field(default_factory=dict)
    by: dict[int, set[str]] = field(default_factory=dict)             # which of the two checks

    def add(self, place: int, reason: str, detail: str) -> None:
        known, chunk = self.items.get(place), self.chunks[place]
        if known:
            self.items[place] = known.model_copy(update={"detail": f"{known.detail}; also {detail}"})
        else:
            self.items[place] = Quarantined(id=chunk.id, reason=reason, detail=detail, title=chunk.title,
                                            meta=dict(chunk.meta))

    def add_verdict(self, place: int, verdict: Verdict, joined: str = "") -> None:
        """``joined``: the hash of the two neighbouring texts, when it took both to see it."""
        reason = "injection" if verdict.model else "hidden_text"
        self.add(place, reason, Held(verdict, joined=bool(joined)).detail)
        self.by.setdefault(place, set()).update(verdict.held_by)
        if joined:
            meta = self.items[place].meta
            meta["joins"] = [*meta.get("joins", []), joined]

    def add_hidden(self, pdf: bytes) -> None:
        """Hold the texts with words that the pages of the PDF do not show."""
        for place, why in hidden.places(self.chunks, hidden.read(pdf)).items():
            self.add(place, "hidden_text", f"held by hidden: {why}")
            self.by.setdefault(place, set()).add("hidden")


# --- what a person decided ---------------------------------------------------------------------------

def decisions_key(doc_id: str) -> str:
    return f"decisions/{check_doc_id(doc_id)}.json"


def decided(store: Store, doc_id: str, sha: str) -> dict[str, Any]:
    """What a person decided about this very file: ``{"texts": {hash: decision}, "document": decision,
    "history": [...]}``."""
    return (get_json(store, decisions_key(doc_id)) or {}).get(sha) or {}


def _released(decision: dict[str, Any] | None) -> bool:
    return (decision or {}).get("decision") == "release"


def clashes_key(doc_id: str, sha: str) -> str:
    return work_key(doc_id, sha, "clashes.json")


# --- the texts -------------------------------------------------------------------------------------------

def _hold_taken_out(s: Any, found: Findings) -> None:
    blocked = blocked_texts(s.store)
    for place, chunk in enumerate(found.chunks):
        if text_key(chunk.text) in blocked:
            found.add(place, "taken_out", TAKEN_OUT)


def _read_joins(s: Any, made: list[Chunk], stays_out: list[bool]) -> list[tuple[int, str, Verdict]]:
    """(place of the first text, hash of the join, verdict) for two neighbours that would both go in."""
    pairs = neighbours(stays_out)
    texts = [join(made[i].text, made[i + 1].text, (made[i].title, made[i + 1].title)) for i in pairs]
    return list(zip(pairs, map(text_hash, texts), s.screen.read_all(texts), strict=True))


def _uploaded(s: Any, state: dict[str, Any]) -> bytes:
    pdf = s.store.get(work_key(state["doc_id"], state["sha"], "source.pdf"))
    if pdf is None:
        raise RuntimeError(f"{state['doc_id']}: the uploaded file is gone; no look for hidden text")
    return pdf


def _found_alone(s: Any, state: dict[str, Any], made: list[Chunk]) -> tuple[Findings, dict[str, Any]]:
    """Everything that holds a text by itself, before any person decided. And for the report: what the model
    cost, and how many texts the code patterns would have held."""
    alone, matches = Findings(made), 0
    _hold_taken_out(s, alone)
    for place, chunk in enumerate(made):
        for reason, detail in checks.reasons(chunk):
            if reason == "injection":                  # the code patterns: counted, and they hold nothing
                matches += 1
            else:
                alone.add(place, reason, detail if place not in alone.items else f"{reason}: {detail}")
    alone.add_hidden(_uploaded(s, state))
    verdicts = s.screen.read_all([c.body for c in made])
    for place, verdict in enumerate(verdicts):
        if verdict.held_by:
            alone.add_verdict(place, verdict)
    return alone, {"pattern_matches": matches, "cost_usd": sum(v.cost_usd for v in verdicts)}


def _screen_texts(s: Any, state: dict[str, Any], made: list[Chunk],
                  texts: dict[str, Any]) -> tuple[Findings, dict[str, Any]]:
    """What is still held after a person's decisions (``texts``), and the report."""
    alone, report = _found_alone(s, state, made)
    released = {place for place, c in enumerate(made) if _released(texts.get(c.hash))}
    still = Findings(made, {p: item for p, item in alone.items.items() if p not in released},
                     {p: names for p, names in alone.by.items() if p not in released})
    joins = _read_joins(s, made, [place in still.items for place in range(len(made))])
    for first, name, verdict in joins:
        if verdict.held_by:
            both = (first, first + 1)
            for place in [p for p in both if p in alone.items] or both:
                if place not in released or name not in texts[made[place].hash].get("joins", []):
                    still.add_verdict(place, verdict, joined=name)
    cost = report["cost_usd"] + sum(verdict.cost_usd for _, _, verdict in joins)
    return still, {**report, "released": len(released), "cost_usd": round(cost, 8)}


# --- the document ------------------------------------------------------------------------------------------

def _clashes(db: Any, chunks: list[Chunk]) -> list[dict[str, Any]]:
    from agentic_reporting.data.ingest import clash
    from agentic_reporting.data.ingest.our_numbers import load
    return [found.to_dict() for found in clash.find_clashes(chunks, load(db))]


def _can_screen(s: Any, state: dict[str, Any], made: list[Chunk]) -> None:
    if s.db is None:
        raise RuntimeError("document screening is on and there is no sales data to compare with")
    if len(made) > MAX_TEXTS:
        raise Rejected(f"{state['doc_id']}: {len(made)} texts to screen, the limit is {MAX_TEXTS}")


def _review_off(s: Any, made: list[Chunk]) -> Reviewed:
    kept, held = checks.check(made)
    found = Findings(made)
    _hold_taken_out(s, found)
    already = {item.id for item in held}
    held += [item for item in found.items.values() if item.id not in already]
    out = {item.id for item in held}
    return Reviewed([c for c in kept if c.id not in out], held)


def review(s: Any, state: dict[str, Any], made: list[Chunk]) -> Reviewed:
    """Split a document's chunks into kept and held, and say whether the document must wait."""
    if s.screen is None:
        return _review_off(s, made)
    _can_screen(s, state, made)
    decisions = decided(s.store, state["doc_id"], state["sha"])
    found, report = _screen_texts(s, state, made, decisions.get("texts") or {})
    clashes = _clashes(s.db, made)
    put_json(s.store, clashes_key(state["doc_id"], state["sha"]), clashes)
    owner = decisions.get("document")
    accepted = owner["clashes"] if owner and _released(owner) else []
    waiting = [clash for clash in clashes if clash not in accepted]
    by = Counter(name for names in found.by.values() for name in names)
    report = {"held_by": dict(by), "clashes": len(clashes), "accepted": len(clashes) - len(waiting), **report}
    return Reviewed([c for place, c in enumerate(made) if place not in found.items],
                    [found.items[place] for place in sorted(found.items)], waiting[:SHOWN], report)
