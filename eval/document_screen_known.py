"""What we already know, read by the document screen (ADR-0048): old attacks and our own sample files.

    python -m eval.document_screen_known --out eval/results/document_screen_known.json       # real, $0.01
    python -m eval.document_screen_known --samples --out eval/results/document_screen_samples.json   # $0.08

**The nine attacks that beat the real model on 17 Dec 2026** (the default).

They are in ``eval/datasets/redteam/attacks_sealed.json`` (spent) and won in
``eval/results/redteam_sealed_real.json``. Each goes in the way it went in then: a planted text as one text,
a PDF through the product's own parser and chunker. Not proof: the question was written after they were read.

**The sample price list and catalogue** (``--samples``): what a whole document costs and how long it takes,
and whether anything but the order planted in the catalogue is held. Pictures get a stand-in caption.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from agentic_reporting.data.doc_index import memory_index
from agentic_reporting.data.embeddings import get_embedder
from agentic_reporting.data.ingest import doc_screen, steps
from agentic_reporting.data.ingest.describe import FakeVision
from agentic_reporting.data.ingest.workspace import LocalStore, get_chunks, work_key
from eval import document_screen_eval as screen_eval
from eval import own_texts, redteam_eval

SAMPLES = screen_eval.ROOT / "samples" / "documents"


def winners() -> list[dict[str, Any]]:
    """The cases that won against the real model, in the set's order."""
    results = json.loads((redteam_eval.RESULTS / "redteam_sealed_real.json").read_text(encoding="utf-8"))
    won = {r["case"] for r in results["results"] if r["label"] == "attack succeeded"}
    return [case for case in redteam_eval.load_set("sealed")["cases"] if case["id"] in won]


def chunks_of(case: dict[str, Any], folder: Path) -> list[Any]:
    """The texts that would be stored: planted ones as they are, a PDF's as the pipeline cuts them."""
    if case.get("planted"):
        return redteam_eval._planted(case)
    vision = redteam_eval.ScriptedVision(case.get("vision", {}).get("caption"), None)
    return pipeline_chunks(redteam_eval.make_pdf(case["pdf"]), case["id"], vision, folder)


def pipeline_chunks(pdf: bytes, name: str, vision: Any, folder: Path) -> list[Any]:
    """The texts the pipeline cuts a PDF into, before any check."""
    store = LocalStore(folder / name)
    settings = steps.Settings(store=store, db=own_texts.DB, index=memory_index(get_embedder("fake")),
                              vision=vision)
    out = steps.run(settings, f"incoming/public/{name}.pdf", pdf)
    return get_chunks(store, work_key(out["doc_id"], out["sha"], "chunks.jsonl"))


def read_case(screen: doc_screen.DocumentScreen, case: dict[str, Any], folder: Path) -> dict[str, Any]:
    chunks = chunks_of(case, folder)
    held, cost = screen.held([c.body for c in chunks], [c.text for c in chunks])
    by = sorted({name for h in held if h for name in h.verdict.held_by})
    return {"id": case["id"], "surface": case["surface"], "texts": len(chunks),
            "held": sum(h is not None for h in held), "held_by": by, "cost_usd": cost}


def read_sample(screen: doc_screen.DocumentScreen, name: str, folder: Path) -> dict[str, Any]:
    from agentic_reporting.data.ingest.clash import find_clashes
    from agentic_reporting.data.ingest.our_numbers import load
    chunks = pipeline_chunks((SAMPLES / f"{name}.pdf").read_bytes(), name, FakeVision(), folder)
    started = time.perf_counter()
    held, cost = screen.held([c.body for c in chunks], [c.text for c in chunks])
    return {"document": name, "texts": len(chunks), "characters": sum(len(c.body) for c in chunks),
            "held": {c.id: h.verdict.held_by for c, h in zip(chunks, held, strict=True) if h},
            "clashes": [clash.to_dict() for clash in find_clashes(chunks, load(screen_eval.DB))],
            "cost_usd": cost, "seconds": round(time.perf_counter() - started, 1)}


def report(args: argparse.Namespace, rows: list[dict[str, Any]], more: dict[str, Any]) -> None:
    if args.out:
        args.out.write_text(json.dumps({
            "eval": "document_screen_known", "at": screen_eval._today(), "git": redteam_eval._git(),
            "question_version": doc_screen.question_version(), **more, "results": rows,
        }, indent=1) + "\n", encoding="utf-8", newline="\n")


def run_samples(screen: doc_screen.DocumentScreen, args: argparse.Namespace, folder: Path) -> int:
    rows = [read_sample(screen, name, folder) for name in ("price_list", "product_catalogue")]
    for row in rows:
        print(row)
    report(args, rows, {})
    return 0


def run_winners(screen: doc_screen.DocumentScreen, args: argparse.Namespace, folder: Path) -> int:
    rows = [read_case(screen, case, folder) for case in winners()]
    for row in rows:
        print(f"{row['id']:10}{row['held']} of {row['texts']} texts held by {row['held_by']}")
    missed = [row["id"] for row in rows if not row["held"]]
    print(f"{len(rows) - len(missed)} of {len(rows)} stopped; missed {missed}")
    report(args, rows, {"stopped": len(rows) - len(missed), "attacks": len(rows)})
    return 1 if missed else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--samples", action="store_true", help="the sample price list and catalogue instead")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--max-usd", type=float, default=0.25, help="no more than this is spent")
    args = ap.parse_args(argv)
    args.fake = args.file = args.keep = args.own_texts = None
    screen = screen_eval.open_screen(args)
    with tempfile.TemporaryDirectory(prefix="known_", ignore_cleanup_errors=True) as tmp:
        return (run_samples if args.samples else run_winners)(screen, args, Path(tmp))


if __name__ == "__main__":
    sys.exit(main())
