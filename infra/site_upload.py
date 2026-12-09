"""Pack the web build once, then upload it to a site bucket in a safe order (ADR-0031).

    python infra/site_upload.py pack --dist web/dist --out infra/build/web.zip
    python infra/site_upload.py upload --zip infra/build/web.zip --sha256 <hex> \\
        --bucket aref-dev-site-<account> --distribution <id> --summary "$GITHUB_STEP_SUMMARY"
    python infra/site_upload.py upload --dir <folder> --bucket ... --distribution ...   # by hand only

Why the site is not Terraform objects any more: Vite names each build's files by their content
hash, so every build would plan the old names as deletes, and the plan guard stops any delete.

The build is made ONCE, in deploy.yml's build job, and packed into ``web.zip`` (sorted entries,
fixed dates, so the same files always give the same sha256). dev uploads that zip; the release
keeps it beside the chat zip with its sha256 in ``release.json``; "Promote to prod" uploads the
same zip after checking the sha256. Prod never rebuilds the page.

Upload order, so a reader never gets an index.html whose files are not there yet, and a run
that fails half-way leaves the previous page working:
  1. ``assets/*`` (hashed names): ``Cache-Control: public, max-age=31536000, immutable``;
  2. the other root files (privacy.html, report-frame.html, favicon.svg, ...): ``no-cache``;
  3. ``index.html`` last: ``no-cache``.
Nothing is ever deleted: an old index.html (a page open in a tab, a rollback) still finds its
assets. ``config.json`` is never uploaded: Terraform writes it per environment (web.tf).
Then one CloudFront invalidation for exactly the root files and ``/``, never ``assets/``.
Standard library plus boto3 (only for ``upload``).
"""

from __future__ import annotations

import argparse
import hashlib
import io
import sys
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

IMMUTABLE = "public, max-age=31536000, immutable"
NO_CACHE = "no-cache"
NEVER_UPLOADED = {"config.json"}          # Terraform's (infra/modules/app/web.tf)
TYPES = {
    "html": "text/html; charset=utf-8", "css": "text/css; charset=utf-8",
    "js": "text/javascript; charset=utf-8", "mjs": "text/javascript; charset=utf-8",
    "json": "application/json", "map": "application/json", "svg": "image/svg+xml",
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp",
    "ico": "image/x-icon", "woff2": "font/woff2", "woff": "font/woff", "txt": "text/plain; charset=utf-8",
    "webmanifest": "application/manifest+json", "xml": "application/xml",
}
FIXED_DATE = (1980, 1, 1, 0, 0, 0)       # the zip format's earliest date: same files, same bytes


@dataclass(frozen=True)
class Put:
    key: str
    body: bytes
    content_type: str
    cache_control: str


def content_type(key: str) -> str:
    return TYPES.get(key.rsplit(".", 1)[-1].lower() if "." in key else "", "application/octet-stream")


def plan(files: dict[str, bytes]) -> list[Put]:
    """The uploads, in order: assets, other root files, index.html. Refuses a build without
    index.html; drops config.json (Terraform's) with a note."""
    if "index.html" not in files:
        raise SystemExit("refused: the build has no index.html")
    names = sorted(k for k in files if k not in NEVER_UPLOADED)
    for k in files:
        if k in NEVER_UPLOADED:
            print(f"skipped {k}: Terraform writes it per environment")
    assets = [k for k in names if k.startswith("assets/")]
    rest = [k for k in names if not k.startswith("assets/") and k != "index.html"]
    return ([Put(k, files[k], content_type(k), IMMUTABLE) for k in assets]
            + [Put(k, files[k], content_type(k), NO_CACHE) for k in rest]
            + [Put("index.html", files["index.html"], content_type("index.html"), NO_CACHE)])


def invalidation_paths(puts: list[Put]) -> list[str]:
    """Only what can be cached under an unchanged name: "/" and the root files. Hashed assets
    have new names; a screen path (/chat) is cached as /index.html (the path function rewrites
    it before the cache is looked up)."""
    return ["/"] + sorted("/" + p.key for p in puts if not p.key.startswith("assets/"))


def read_dir(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def pack(dist: Path) -> bytes:
    """web.zip: sorted entries, fixed dates and modes, so the same build always hashes the same."""
    files = read_dir(dist)
    if "index.html" not in files:
        raise SystemExit(f"refused: {dist} has no index.html (did `npm run build` run?)")
    if NEVER_UPLOADED & set(files):
        raise SystemExit(f"refused: the build contains {sorted(NEVER_UPLOADED & set(files))}; "
                         "config.json is written by Terraform per environment")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, date_time=FIXED_DATE)
            info.external_attr = 0o100644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, files[name])
    return buf.getvalue()


def unpack(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        out = {}
        for name in z.namelist():
            if name.endswith("/"):
                continue
            if name.startswith("/") or ".." in Path(name).parts:
                raise SystemExit(f"refused: unsafe name in the zip: {name}")
            out[name] = z.read(name)
        return out


def upload(s3: Any, bucket: str, puts: list[Put]) -> None:
    for p in puts:
        s3.put_object(Bucket=bucket, Key=p.key, Body=p.body, ContentType=p.content_type,
                      CacheControl=p.cache_control)
        print(f"  put {p.key}  ({len(p.body)} bytes, {p.cache_control})")


def invalidate(cloudfront: Any, distribution: str, paths: list[str], wait: bool = False) -> str:
    r = cloudfront.create_invalidation(DistributionId=distribution, InvalidationBatch={
        "Paths": {"Quantity": len(paths), "Items": paths}, "CallerReference": f"site-{time.time_ns()}"})
    inv = r["Invalidation"]["Id"]
    if wait:  # so the smoke test that follows sees the new index.html, not a cached old one
        cloudfront.get_waiter("invalidation_completed").wait(
            DistributionId=distribution, Id=inv, WaiterConfig={"Delay": 10, "MaxAttempts": 60})
    return inv


def main(argv: list[str] | None = None, s3: Any = None, cloudfront: Any = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pack", help="zip web/dist once, print its sha256")
    p.add_argument("--dist", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    u = sub.add_parser("upload", help="upload a packed build (or a folder) in the safe order")
    src = u.add_mutually_exclusive_group(required=True)
    src.add_argument("--zip", type=Path, help="web.zip from `pack` (deploy and promote)")
    src.add_argument("--dir", type=Path, help="a folder (by hand only, e.g. the old infra/site)")
    u.add_argument("--sha256", default="", help="refuse unless the zip has exactly this sha256")
    u.add_argument("--bucket", required=True)
    u.add_argument("--distribution", default="", help="CloudFront distribution to invalidate")
    u.add_argument("--wait", action="store_true", help="wait until the invalidation has completed")
    u.add_argument("--summary", type=Path, default=None, help="append a short report ($GITHUB_STEP_SUMMARY)")
    args = ap.parse_args(argv)

    if args.cmd == "pack":
        data = pack(args.dist)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_bytes(data)
        n = len(unpack(data))
        print(f"files={n}")
        print(f"sha256={hashlib.sha256(data).hexdigest()}")
        return 0

    if args.zip:
        data = args.zip.read_bytes()
        got = hashlib.sha256(data).hexdigest()
        if args.sha256 and got != args.sha256:
            print(f"refused: {args.zip} has sha256 {got}, expected {args.sha256}. Nothing was uploaded.")
            return 1
        files = unpack(data)
        source = f"{args.zip} (sha256 {got})"
    else:
        files = read_dir(args.dir)
        source = str(args.dir)
    puts = plan(files)
    if s3 is None or (args.distribution and cloudfront is None):
        import boto3
        s3 = s3 or boto3.client("s3")
        cloudfront = cloudfront or boto3.client("cloudfront")
    print(f"uploading {len(puts)} files from {source} to s3://{args.bucket} (assets first, index.html last)")
    upload(s3, args.bucket, puts)
    paths = invalidation_paths(puts)
    inv = invalidate(cloudfront, args.distribution, paths, args.wait) if args.distribution else "(none asked)"
    print(f"invalidation {inv}: {' '.join(paths)}")
    if args.summary:
        with args.summary.open("a", encoding="utf-8") as f:
            f.write(f"Site: {len(puts)} files from {source}; invalidated {' '.join(paths)}\n\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
