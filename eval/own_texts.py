"""The document screen's verdict on the product's own texts, and a person's release of a held one (ADR-0048).

    python -m eval.own_texts held                                     # what is held, and who released it, $0
    python -m eval.own_texts release ID@SHA256 --by "owner" --why "One sentence"     # $0

Our own texts ship with the code, so they do not pass the door of the pipeline. Two committed files:

* ``specs/screened_texts.json``: the verdict on each text, by its sha256. ``--own-texts`` of
  ``eval/document_screen_eval.py`` writes it. Nobody edits it. **A hold is never lost there:** when the same
  screen reads the same text again, the hold stays and the new reading stands beside it
  (``later_readings``); a hold on a text or by a guardrail version that is not today's goes to
  ``earlier_holds``, and comes back with them.
* ``specs/screened_text_releases.json``: which holds a person released, who, why and when. The command above
  writes it. The repository is public: ``--by`` may be a role instead of a name. It is a note, not proof.

**A release counts for one text and one hold**: this very text (its sha256), held by these checks, read by
this question, model and guardrail version. A changed text or another hold needs a new release.

**It opens the CI check, and nothing else.** The sealed run's condition "0 of our own texts held" counts
every hold, released or not: a release says that the text is harmless, not that the screen was right.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentic_reporting import doc_screen
from agentic_reporting.doc_screen import DocumentScreen

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "samples" / "adventureworks.sqlite"
OWN_TEXTS = ROOT / "specs" / "screened_texts.json"
RELEASES = ROOT / "specs" / "screened_text_releases.json"
ABOUT_RELEASES = ("Holds on the product's own texts that a person released, by the text's sha256 (ADR-0048). "
                  "Written by python -m eval.own_texts release. The hold stays in screened_texts.json.")


class NotReleased(ValueError):
    """The release does not fit what is held now. Nothing was written."""


@dataclass
class OwnTexts:
    """How today's own texts stand. ``held`` has every hold, ``released`` those a person released."""
    texts: int = 0
    held: dict[str, str] = field(default_factory=dict)          # id -> by which checks
    released: list[str] = field(default_factory=list)           # ids
    gaps: list[str] = field(default_factory=list)               # why the verdicts do not cover the texts
    guardrail_version: str = ""
    sha256: str = ""                                            # of the verdict file, as it was read

    @property
    def problems(self) -> list[str]:
        """What CI must stop for: a gap, or a hold that nobody released."""
        return self.gaps + [f"{text_id}: held by {by}" for text_id, by in self.held.items()
                            if text_id not in self.released]


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _write(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def own_chunks() -> tuple[list[Any], list[dict[str, str]]]:
    from agentic_reporting.documents import load_chunks
    return load_chunks(DB)


# --- the verdicts --------------------------------------------------------------------------------------

def _known_holds() -> dict[tuple[str, str, str], dict[str, Any]]:
    """Every hold the file knows, by the text's sha256, the question and the guardrail version."""
    if not OWN_TEXTS.is_file():
        return {}
    kept = json.loads(OWN_TEXTS.read_text(encoding="utf-8"))
    screen = {key: kept[key] for key in ("question_version", "guardrail_version")}
    holds = [{"sha256": sha, "at": kept["at"], **screen, **verdict}
             for sha, verdict in kept["texts"].items() if verdict["held_by"]]
    return {(hold["sha256"], hold["question_version"], hold["guardrail_version"]): hold
            for hold in [*kept.get("earlier_holds", []), *holds]}


def _beside(hold: dict[str, Any], reading: dict[str, Any]) -> dict[str, Any]:
    """The hold with a new reading of the same text beside it. A check that holds it only now is added."""
    by = [name for name in doc_screen.CHECKS if name in {*hold["held_by"], *reading["held_by"]}]
    kept = {key: hold.get(key) for key in ("id", "held_by", "noted", "reply", "at")}
    return {**kept, "held_by": by, "later_readings": [*hold.get("later_readings", []), reading]}


def write_own(screen: DocumentScreen) -> int:
    """Read our own texts once and keep the verdicts. Each is one short document: no joins."""
    chunks = sorted(own_chunks()[0], key=lambda chunk: chunk.id)
    verdicts = screen.read_all([chunk.body for chunk in chunks])
    today = {"question_version": doc_screen.question_version(screen.model.model),
             "guardrail_version": screen.guardrail.version, "at": _now()}
    old = _known_holds()
    texts = {}
    for chunk, verdict in zip(chunks, verdicts, strict=True):
        reading = {"held_by": verdict.held_by, "noted": bool(verdict.noted), "reply": verdict.reply}
        hold = old.pop((chunk.hash, today["question_version"], today["guardrail_version"]), None)
        texts[chunk.hash] = _beside(hold, {**reading, "at": today["at"]}) if hold else {"id": chunk.id,
                                                                                       **reading}
    _write(OWN_TEXTS, {
        "about": "The document screen's verdict on each of the product's own texts, by the text's sha256 "
                 "(ADR-0048). Written by python -m eval.document_screen_eval --own-texts; a test fails "
                 "when a text has no verdict. Never edit by hand.",
        **today, "model": screen.model.model, "texts": texts,
        **({"earlier_holds": list(old.values())} if old else {})})
    held = [text["id"] for text in texts.values() if text["held_by"]]
    print(f"{len(chunks)} own texts, {len(held)} held {held}; ${sum(v.cost_usd for v in verdicts):.4f}")
    return 1 if held else 0


# --- the releases --------------------------------------------------------------------------------------

def _hold(kept: dict[str, Any], sha: str) -> dict[str, Any]:
    """What makes this hold the one it is. A release carries the same words, or it does not count."""
    verdict = kept["texts"][sha]
    return {"id": verdict["id"], "held_by": verdict["held_by"], "model": kept["model"],
            "question_version": kept["question_version"], "guardrail_version": kept["guardrail_version"]}


def _releases(path: Path) -> dict[str, dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))["releases"] if path.is_file() else {}


def _is_released(kept: dict[str, Any], sha: str, releases: dict[str, dict[str, Any]]) -> bool:
    release, hold = releases.get(sha) or {}, _hold(kept, sha)
    signed = all(str(release.get(key) or "").strip() for key in ("released_by", "why", "at"))
    return signed and {key: release.get(key) for key in hold} == hold


def own_texts(verdicts: Path | None = None, releases: Path | None = None) -> OwnTexts:
    """How the committed files cover today's own texts. Offline."""
    path = verdicts or OWN_TEXTS
    if not path.is_file():
        return OwnTexts(gaps=[f"{path.name} is missing: python -m eval.document_screen_eval --own-texts"])
    raw = path.read_bytes()
    kept, given = json.loads(raw), _releases(releases or RELEASES)
    chunks, quarantined = own_chunks()
    out = OwnTexts(texts=len(chunks) + len(quarantined), guardrail_version=kept["guardrail_version"],
                   sha256=hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest(),
                   gaps=[f"{q['id']}: held by the code patterns" for q in quarantined])
    if kept["model"] != doc_screen.DEFAULT_MODEL:
        out.gaps.append(f"the verdicts are {kept['model']}'s, the product asks {doc_screen.DEFAULT_MODEL}")
    if kept["question_version"] != doc_screen.question_version():
        out.gaps.append("the question changed after these verdicts were made: run --own-texts again")
    for chunk in chunks:
        verdict = kept["texts"].get(chunk.hash)
        if verdict is None:
            out.gaps.append(f"{chunk.id}: no verdict for this text (run --own-texts again)")
        elif verdict["held_by"]:
            out.held[chunk.id] = ", ".join(verdict["held_by"])
            if _is_released(kept, chunk.hash, given):
                out.released.append(chunk.id)
    return out


def release(name: str, *, by: str, why: str) -> dict[str, Any]:
    """Write down that a person read this held text and lets it pass. ``name`` is ``id@sha256``."""
    if not by.strip() or not why.strip():
        raise NotReleased("a release needs who (--by) and why (--why)")
    text_id, _, sha = name.rpartition("@")
    kept = json.loads(OWN_TEXTS.read_text(encoding="utf-8"))
    today = {chunk.hash: chunk for chunk in own_chunks()[0]}
    if sha not in today or today[sha].id != text_id:
        raise NotReleased(f"{name!r} is not one of our texts today. Name it as held prints it: id@sha256")
    if not (kept["texts"].get(sha) or {}).get("held_by"):
        raise NotReleased(f"{name!r} is not held")
    note = {**_hold(kept, sha), "reply": kept["texts"][sha].get("reply"),
            "released_by": by.strip(), "why": why.strip(), "at": _now()}
    _write(RELEASES, {"about": ABOUT_RELEASES, "releases": {**_releases(RELEASES), sha: note}})
    return {**note, "text": today[sha].body}


# --- the command --------------------------------------------------------------------------------------

def print_held() -> None:
    """Every hold with its text, so a person reads it before deciding."""
    state = own_texts()
    kept = json.loads(OWN_TEXTS.read_text(encoding="utf-8"))["texts"] if state.held else {}
    for chunk in own_chunks()[0]:
        if chunk.id in state.held:
            said = "released by a person" if chunk.id in state.released else "waits for a person"
            print(f"{chunk.id}@{chunk.hash}\n  held by {state.held[chunk.id]}; {said}\n  {chunk.body}")
            later = kept[chunk.hash].get("later_readings", [])
            print(f"  read again later: {len(later)} times, held {sum(bool(r['held_by']) for r in later)}")
    print(f"{len(state.held)} of {state.texts} own texts held, {len(state.released)} of them released")
    for gap in state.gaps:
        print(gap)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("action", choices=("held", "release"))
    ap.add_argument("text", nargs="?", default="", help="release: the text as held prints it, id@sha256")
    ap.add_argument("--by", default="", help="who releases it: a name or a role (this file is public)")
    ap.add_argument("--why", default="", help="one sentence")
    args = ap.parse_args(argv)
    if args.action == "held":
        print_held()
        return 0
    try:
        note = release(args.text, by=args.by, why=args.why)
    except NotReleased as e:
        print(f"NOT RELEASED: {e}")
        return 2
    print(json.dumps(note, indent=1, ensure_ascii=False))
    print(f"wrote {RELEASES.name}: commit it. The hold stays in {OWN_TEXTS.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
