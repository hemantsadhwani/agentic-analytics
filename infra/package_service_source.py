"""Make the source zip CodeBuild turns into the agent service image (ADR-0029).

    python infra/package_service_source.py     # offline -> infra/build/service_source.zip

The zip's root is the Docker build context:

* ``Dockerfile`` and ``buildspec.yml`` (from ``infra/service/``);
* ``requirements.txt``: the pinned Linux arm64 set (``infra/linux_deps.py service --write``);
* ``app/``: exactly what the chat Lambda zip holds, made by the SAME functions
  (``build_chat_lambda.copy_code``): the package, the forecasting read side, specs, skills and
  the warehouse. So the image and the zip run the same files;
* ``source_manifest.json``: the commit, the files and a content hash.

No step calls AWS. The document index is not in the image: it is in S3 Vectors (ADR-0041).

It prints the image tag: the commit plus the content hash, so the same content gives the
same tag and a deploy can tell "new code" from "rebuilt the same thing".
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CTX = HERE / "build" / "service_ctx"
OUT = HERE / "build" / "service_source.zip"
FIXED_DATE = (1980, 1, 1, 0, 0, 0)
# rw-r--r--, recorded in every entry. Python leaves it 0, which a Linux unzip turns into a file
# nobody may read; the image's user (uid 10001, or Lambda's own) must read every file.
READABLE = (0o100644 << 16)

sys.path.insert(0, str(HERE))
from build_chat_lambda import check_db, copy_code  # noqa: E402
from package_pipeline_source import git_commit  # noqa: E402


def stage(ctx: Path) -> None:
    req = HERE / "service" / "requirements.txt"
    if not req.is_file():
        raise SystemExit(f"missing {req}: run  python infra/linux_deps.py service --check --write")
    check_db()
    shutil.rmtree(ctx, ignore_errors=True)
    app = ctx / "app"
    app.mkdir(parents=True)
    copy_code(app)                      # the same files the chat Lambda zip gets
    (app / ".agentic_reporting").mkdir(exist_ok=True)
    shutil.copy2(HERE / "service" / "Dockerfile", ctx / "Dockerfile")
    shutil.copy2(HERE / "service" / "buildspec.yml", ctx / "buildspec.yml")
    shutil.copy2(req, ctx / "requirements.txt")


def write_zip(ctx: Path, out: Path, commit: str) -> dict[str, str]:
    files = sorted(p.relative_to(ctx).as_posix() for p in ctx.rglob("*")
                   if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc")
    digest = hashlib.sha256()
    for name in files:
        digest.update(name.encode() + b"\0" + (ctx / name).read_bytes() + b"\0")
    content = digest.hexdigest()
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in files:
            info = zipfile.ZipInfo(name, FIXED_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = READABLE  # not 0: the image runs as a non-root user
            z.writestr(info, (ctx / name).read_bytes())
        manifest = {"git_commit": commit, "content_sha256": content, "files": files}
        info = zipfile.ZipInfo("source_manifest.json", FIXED_DATE)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = READABLE
        z.writestr(info, json.dumps(manifest, indent=1, sort_keys=True))
    return {"commit": commit, "content": content, "files": str(len(files)),
            "tag": f"{commit if commit != 'unknown' else 'nogit'}-{content[:10]}"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--commit", default=None, help="commit label (default: git, else 'unknown')")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    stage(CTX)
    info = write_zip(CTX, args.out, args.commit or git_commit())
    print(f"wrote {args.out} ({args.out.stat().st_size / 1e6:.1f} MB, {info['files']} files, "
          f"commit {info['commit']})")
    print(f"IMAGE_TAG={info['tag']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
