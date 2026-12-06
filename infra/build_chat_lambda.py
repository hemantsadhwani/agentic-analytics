"""Build the chat Lambda zip: the package, the forecast read side, Linux wheels, data, index.

    python infra/build_chat_lambda.py --no-index          # offline: everything but the index
    AWS_PROFILE=agentic python infra/build_chat_lambda.py # the real build (calls Titan once)
    -> infra/build/chat_lambda.zip

Runs on Windows or macOS: the dependencies are Linux ARM64 wheels for Python 3.12,
installed with ``pip --platform`` and ``--no-deps`` from the pinned list in
``infra/linux_deps.py``, so no Docker is needed. boto3 is not packed: the runtime has it.

What goes in, and why:

* ``agentic_reporting/``: the chatbot, the API handler (``cloud_api``), the providers.
* ``forecasting/``: **the read side only** (``READ_SIDE``): the MCP server, its client, the
  tools, the contracts, the store reader, the S3 store cache, the MCP Lambda handler. No
  pipeline, so no pandas or LightGBM in this zip.
* ``specs/`` and ``skills/``: the metrics, entities and document sources the chatbot reads.
* ``samples/adventureworks.sqlite``: the warehouse, read-only. The build refuses a file
  without the ``FactSales`` view (ADR-0014): company totals would then fail in the cloud.
* ``.agentic_reporting/docs_adventureworks_titan.sqlite``: the document index, built here
  with Titan embeddings (``build_index``, about 3,400 tokens, under $0.0001) so a cold
  start embeds nothing. This is the ONE step that calls AWS; ``--no-index`` skips it, and
  the Lambda then embeds every chunk at its first cold start instead (slower, same cost).

The forecast store is NOT packed: it changes every pipeline run, so it lives in S3 and the
Lambda reads it at cold start (``forecasting/remote_store.py``).
"""

from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILD = HERE / "build"
PKG = BUILD / "chat_pkg"
ZIP = BUILD / "chat_lambda.zip"
DB = ROOT / "samples" / "adventureworks.sqlite"
SALES_VIEW = "FactSales"
# The forecasting modules the chat and the MCP Lambda import (a test checks this list is closed).
READ_SIDE = ["__init__.py", "contracts.py", "tools.py", "store.py", "mcp_server.py", "client.py",
             "remote_store.py", "mcp_lambda.py"]
ZIP_LIMIT_MB = 50       # direct upload of a zip to Lambda
UNZIPPED_LIMIT_MB = 250

sys.path.insert(0, str(HERE))
from linux_deps import PROVIDED, ROOTS, closure, platform_args  # noqa: E402


def check_db(db: Path = DB) -> None:
    """Fail early, in plain words, if the warehouse is missing or has no sales view."""
    if not db.is_file():
        raise SystemExit(f"missing {db}: run  python samples/load_adventureworks.py")
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        found = con.execute("SELECT 1 FROM sqlite_master WHERE type = 'view' AND name = ?",
                            (SALES_VIEW,)).fetchone()
    finally:
        con.close()
    if not found:
        raise SystemExit(f"{db.name} has no {SALES_VIEW} view, so company totals would fail. "
                         "Run  python -m samples.load_adventureworks --views-only  and build again.")


def install_deps(pkg: Path) -> dict[str, str]:
    pins, _ = closure(ROOTS["chat"], "arm64")
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                    "--no-deps", "--target", str(pkg), *platform_args("arm64"),
                    *[f"{n}=={v}" for n, v in pins.items()]], check=True)
    return pins


def copy_code(pkg: Path) -> None:
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
    shutil.copytree(ROOT / "agentic_reporting", pkg / "agentic_reporting", ignore=ignore)
    (pkg / "forecasting").mkdir()
    for name in READ_SIDE:
        shutil.copy2(ROOT / "forecasting" / name, pkg / "forecasting" / name)
    for folder in ("specs", "skills"):
        shutil.copytree(ROOT / folder, pkg / folder, ignore=ignore)
    (pkg / "samples").mkdir()
    shutil.copy2(DB, pkg / "samples" / DB.name)


def build_index(pkg: Path) -> None:
    """The document index, embedded with Titan: the same embedder the Lambda uses.
    CALLS AWS BEDROCK (credentials from the standard chain, e.g. AWS_PROFILE=agentic)."""
    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("AWS_REGION", "ap-south-1")
    from agentic_reporting.doc_index import DocIndex
    from agentic_reporting.documents import load_chunks
    from agentic_reporting.embeddings import get_embedder
    chunks, quarantined = load_chunks(DB)
    idx_dir = pkg / ".agentic_reporting"
    idx_dir.mkdir(exist_ok=True)
    index = DocIndex(idx_dir / f"docs_{DB.stem}_titan.sqlite", get_embedder("titan"))
    stats = index.sync(chunks)
    index.close()
    print(f"index: {stats['added']} chunks, {stats['embed_tokens']} tokens, "
          f"${stats['embed_cost_usd']:.6f}; quarantined {len(quarantined)}")


def write_zip(pkg: Path, out: Path) -> tuple[float, float]:
    """Zip ``pkg``; returns (zipped MB, unzipped MB)."""
    raw = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in sorted(pkg.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts:
                z.write(p, p.relative_to(pkg).as_posix())
                raw += p.stat().st_size
    return out.stat().st_size / 1e6, raw / 1e6


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--no-index", action="store_true",
                    help="skip the Titan index (no AWS call; for an offline size check)")
    args = ap.parse_args(argv)
    check_db()
    shutil.rmtree(PKG, ignore_errors=True)
    ZIP.unlink(missing_ok=True)
    PKG.mkdir(parents=True)
    pins = install_deps(PKG)
    print(f"dependencies ({len(pins)}, Linux arm64, CPython 3.12; not packed: "
          f"{', '.join(sorted(PROVIDED))}):")
    print("  " + " ".join(f"{n}=={v}" for n, v in pins.items()))
    copy_code(PKG)
    if args.no_index:
        print("index: SKIPPED (--no-index); the Lambda will embed the chunks at its first cold start")
    else:
        build_index(PKG)
    zipped, unzipped = write_zip(PKG, ZIP)
    print(f"wrote {ZIP} ({zipped:.1f} MB zipped, limit {ZIP_LIMIT_MB}; "
          f"{unzipped:.1f} MB unzipped, limit {UNZIPPED_LIMIT_MB})")
    if zipped >= ZIP_LIMIT_MB or unzipped >= UNZIPPED_LIMIT_MB:
        print("TOO BIG for a direct upload: see docs/adr/0023 (upload through the artifacts bucket)")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
