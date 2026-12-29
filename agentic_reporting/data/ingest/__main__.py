"""Ingest files by hand, on a laptop: the same steps the cloud runs, one after another.

    python -m agentic_reporting.data.ingest samples/documents/price_list.pdf
    python -m agentic_reporting.data.ingest *.pdf --folder public --parser own --vision fake
    python -m agentic_reporting.data.ingest --status

``--vision fake`` (the default) costs nothing and sees nothing: pictures get a stand-in caption
and a scanned page stays unread. Name a Bedrock model (``--vision google.gemma-3-12b-it``) for a
real run; that calls the model and costs money, a few tenths of a cent per page with a picture.

The chunks go into the document index named by ``DOC_INDEX_BUCKET``. With the fake embedder and no
bucket the index is in memory and ends with the command: a check of the steps, not an upload.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from agentic_reporting.core import jsonlines
from agentic_reporting.data.doc_index import open_index
from agentic_reporting.data.embeddings import get_embedder
from agentic_reporting.data.ingest import steps
from agentic_reporting.data.ingest.describe import BedrockVision, FakeVision
from agentic_reporting.data.ingest.workspace import default_url, get_json, open_store


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="*", type=Path)
    ap.add_argument("--store", default=None, help="a folder or s3://bucket/prefix (default: $INGEST_STORE)")
    ap.add_argument("--db", type=Path, default=Path("samples/adventureworks.sqlite"))
    ap.add_argument("--folder", default="public", help="the upload folder: it decides who may read")
    ap.add_argument("--parser", default="own", choices=("own", "textract", "bda"))
    ap.add_argument("--vision", default="fake", help="'fake' or a Bedrock model id with image input")
    ap.add_argument("--second", default=None, help="a second model for scanned pages")
    ap.add_argument("--embedder", default=os.environ.get("EMBEDDER") or "fake")
    ap.add_argument("--force", action="store_true", help="redo a file that is already indexed")
    ap.add_argument("--status", action="store_true", help="print every document's record and stop")
    args = ap.parse_args(argv)

    store = open_store(args.store or default_url())
    index = open_index(args.db.stem, get_embedder(args.embedder))
    if args.status:
        for key in store.keys("records/"):
            r = get_json(store, key) or {}
            print(f"{r.get('doc_id', key):32} {r.get('status', '?'):9} chunks={r.get('chunks')} "
                  f"quarantined={r.get('quarantined')} cost=${r.get('cost_usd', 0)}")
        print(json.dumps(index.parts(), indent=1))
        return 0
    prefix, folders = steps.load_folders()
    vision = FakeVision() if args.vision == "fake" else BedrockVision(args.vision)
    second = BedrockVision(args.second) if args.second else None
    s = steps.Settings(store=store, db=args.db if args.db.exists() else None,
                       index=index, vision=vision, second=second,
                       parser=args.parser, folders=folders, prefix=prefix)
    bad = 0
    for path in args.files:
        out = steps.run(s, f"{prefix}{args.folder}/{path.name}", path.read_bytes(), force=args.force)
        bad += out["status"] not in ("indexed", "unchanged")
        jsonlines.emit({k: out.get(k) for k in ("doc_id", "status", "cause", "parse", "describe",
                                                "chunk", "check", "cost_usd")})
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
