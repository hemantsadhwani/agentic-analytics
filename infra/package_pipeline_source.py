"""Make the source zip CodeBuild turns into the pipeline image.

    python infra/package_pipeline_source.py              # -> infra/build/pipeline_source.zip
    python infra/package_pipeline_source.py --commit abc1234

It prints the image tag to use and the two commands that upload the zip and start the build
(the runbook, ``docs/runbooks/dev_deploy.md``, has them in order).

What goes in: ``forecasting/`` (the code, its SQL, ``Dockerfile.lambda`` and the pinned
``requirements-lambda.txt``; never ``forecasting/out/``), ``agentic_reporting/``, ``specs/``,
``demand_agent/`` (the demand-planning agent, ADR-0036: two more functions run this same image
with their own command), ``sales_pipeline/`` (ADR-0047, one more command) with the file that knows the
pinned source files' columns (``samples/load_adventureworks.py``; its data is not packed), the open
golden questions (the learning loop, ADR-0046, tests every new word on them), ``infra/buildspec.yml``,
and ``source_manifest.json`` (the commit, the files and a content hash). No data: the pipeline reads the
warehouse from S3 when it runs.

The zip is **reproducible**: files in a fixed order with a fixed date, so the same code gives
the same bytes. The suggested tag ends with the content hash, so a new tag means new code,
and the pipeline Lambda (which pins its image by tag) changes only when the code does.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = HERE / "build" / "pipeline_source.zip"
FOLDERS = ("forecasting", "agentic_reporting", "specs", "demand_agent", "sales_pipeline")
SAMPLE_CODE = ("samples/__init__.py", "samples/load_adventureworks.py")
# Every file is packed as rw-r--r--. Left unset, Python packs it as rw------- when the zip is made
# on Linux (CI). CodeBuild and Docker keep that mode, the image's files belong to root, and Lambda
# runs the function as another user: every import fails with "Permission denied". Found on
# 16 Dec 2026 by the demand agent's first call on dev. The pipeline function had not run on a
# CI-built image until then (its schedule is monthly), so nothing had shown it.
READABLE = 0o100644 << 16
# The open question files the learning loop reads (agentic_reporting/learning/regression.py). Never a
# held-out or sealed set: those measure a release, once.
QUESTIONS = tuple(f"eval/datasets/golden/{name}.json" for name in (
    "chat_forecast_questions", "chat_plain_dev_adventureworks", "chat_questions_adventureworks",
    "cypher_questions_adventureworks", "ingest_questions_adventureworks",
    "investigate_hard_questions_adventureworks", "investigate_questions_adventureworks",
    "rag_questions_adventureworks"))
EXTRA = ("infra/buildspec.yml", *QUESTIONS)
SKIP_PARTS = {"__pycache__", "out", ".pytest_cache"}
FIXED_DATE = (1980, 1, 1, 0, 0, 0)       # the earliest date a zip can hold


def git_commit() -> str:
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                           timeout=10, cwd=ROOT)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else "unknown"


def source_files() -> list[str]:
    files = [p.relative_to(ROOT).as_posix() for folder in FOLDERS for p in (ROOT / folder).rglob("*")
             if p.is_file() and not SKIP_PARTS & set(p.relative_to(ROOT).parts)
             and p.suffix != ".pyc"]
    files += [name for name in SAMPLE_CODE if (ROOT / name).is_file()]
    return sorted(files + list(EXTRA))


def build(out: Path, commit: str) -> dict[str, str]:
    files = source_files()
    # The two demand handlers too: the functions name them as the image's command
    # (infra/modules/app/demand.tf), so an image without them would fail only when called.
    for must in ("forecasting/Dockerfile.lambda", "forecasting/requirements-lambda.txt",
                 "forecasting/sql/demand_monthly.sql", "infra/buildspec.yml",
                 "demand_agent/lambda_front.py", "demand_agent/worker.py", *QUESTIONS):
        if must not in files or not (ROOT / must).is_file():
            raise SystemExit(f"missing {must}: the image cannot be built without it")
    digest = hashlib.sha256()
    for name in files:
        digest.update(name.encode() + b"\0" + (ROOT / name).read_bytes() + b"\0")
    content = digest.hexdigest()
    manifest = {"git_commit": commit, "content_sha256": content, "files": files}
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in files:
            info = zipfile.ZipInfo(name, FIXED_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = READABLE
            z.writestr(info, (ROOT / name).read_bytes())
        info = zipfile.ZipInfo("source_manifest.json", FIXED_DATE)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = READABLE
        z.writestr(info, json.dumps(manifest, indent=1, sort_keys=True))
    return {"commit": commit, "content": content,
            "tag": f"{commit if commit != 'unknown' else 'nogit'}-{content[:10]}"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--commit", default=None, help="commit label (default: git, else 'unknown')")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    info = build(args.out, args.commit or git_commit())
    print(f"wrote {args.out} ({args.out.stat().st_size / 1e6:.2f} MB, "
          f"{len(source_files())} files, commit {info['commit']})")
    print(f"IMAGE_TAG={info['tag']}")
    print("next (see docs/runbooks/dev_deploy.md):")
    print(f'  aws s3 cp {args.out.relative_to(ROOT).as_posix()} "s3://$ART/build/pipeline_source.zip"')
    print(f'  aws codebuild start-build --project-name "$CODEBUILD" '
          f'--environment-variables-override name=IMAGE_TAG,value={info["tag"]},type=PLAINTEXT')
    return 0


if __name__ == "__main__":
    sys.exit(main())
