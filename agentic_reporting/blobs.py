"""Files: published reports, previews. A local folder, or S3 in the cloud (ADR-0020).

    from agentic_reporting.blobs import open_blobs
    blobs = open_blobs()                         # $BLOB_STORE, else .agentic_reporting/blobs
    where = blobs.put("reports/2026-11/mbr.html", html_bytes, "text/html")

URL forms: ``file:///path/to/folder`` or ``s3://bucket/optional/prefix``.

A key is a relative path with forward slashes, made of ``[A-Za-z0-9._-]`` segments. ``..``,
``.``, a leading slash, a backslash and a drive letter are all refused, so a key can never
point outside the folder or the prefix. Nothing in the product uses this module yet; a
later package wires report publishing to it.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Protocol

DEFAULT_ROOT = Path(".agentic_reporting") / "blobs"
_SEGMENT = re.compile(r"[A-Za-z0-9._-]{1,128}")


def check_key(key: object, *, prefix: bool = False) -> str:
    """Return ``key`` if safe, else raise ``ValueError``.

    With ``prefix=True`` the empty string and a trailing ``/`` are allowed too (for ``keys``).
    """
    if not isinstance(key, str) or len(key) > 512:
        raise ValueError(f"bad blob key: {key!r}")
    if prefix and key == "":
        return key
    body = key[:-1] if prefix and key.endswith("/") else key
    parts = body.split("/")
    if not all(_SEGMENT.fullmatch(p) and p not in (".", "..") for p in parts):
        raise ValueError(f"bad blob key: {key!r} (relative, '/'-separated, [A-Za-z0-9._-], no '..')")
    return key


class BlobStore(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> str: ...
    def get(self, key: str) -> bytes | None: ...
    def exists(self, key: str) -> bool: ...
    def keys(self, prefix: str = "") -> list[str]: ...


class LocalBlobs:
    """Files under one folder. ``content_type`` is not stored: the file extension says it."""

    def __init__(self, root: str | Path = DEFAULT_ROOT) -> None:
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        p = (self.root / check_key(key)).resolve()
        # Belt and braces: the key rule already forbids escaping, this checks the result.
        if not p.is_relative_to(self.root.resolve()):
            raise ValueError(f"bad blob key: {key!r} (outside the folder)")
        return p

    def put(self, key: str, data: bytes, content_type: str) -> str:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp-write")
        tmp.write_bytes(data)
        os.replace(tmp, p)       # a reader sees the old file or the new one, never half of one
        return str(p)

    def get(self, key: str) -> bytes | None:
        p = self._path(key)
        return p.read_bytes() if p.is_file() else None

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def keys(self, prefix: str = "") -> list[str]:
        check_key(prefix, prefix=True)
        if not self.root.is_dir():
            return []
        found = (f.relative_to(self.root).as_posix() for f in self.root.rglob("*") if f.is_file())
        return sorted(k for k in found if k.startswith(prefix) and not k.endswith(".tmp-write"))


class S3Blobs:
    """Objects in one S3 bucket, under an optional prefix. Tested only against ``moto``."""

    def __init__(self, bucket: str, prefix: str = "", client: Any = None) -> None:
        self.bucket = bucket
        self.prefix = check_key(prefix.rstrip("/") + "/", prefix=True) if prefix else ""
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3
            self._client = boto3.client("s3")
        return self._client

    def put(self, key: str, data: bytes, content_type: str) -> str:
        full = self.prefix + check_key(key)
        self.client.put_object(Bucket=self.bucket, Key=full, Body=data, ContentType=content_type)
        return f"s3://{self.bucket}/{full}"

    def get(self, key: str) -> bytes | None:
        try:
            out = self.client.get_object(Bucket=self.bucket, Key=self.prefix + check_key(key))
        except self.client.exceptions.NoSuchKey:
            return None
        return out["Body"].read()

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError
        try:
            self.client.head_object(Bucket=self.bucket, Key=self.prefix + check_key(key))
            return True
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return False
            raise

    def keys(self, prefix: str = "") -> list[str]:
        check_key(prefix, prefix=True)
        out: list[str] = []
        pages = self.client.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=self.prefix + prefix)
        for page in pages:
            out.extend(o["Key"][len(self.prefix):] for o in page.get("Contents", []))
        return sorted(out)


def open_blobs(url: str | None = None) -> BlobStore:
    """Open ``url``, else ``$BLOB_STORE``, else a local folder ``.agentic_reporting/blobs``."""
    url = url or os.environ.get("BLOB_STORE")
    if not url:
        return LocalBlobs(DEFAULT_ROOT)
    if url.startswith("file://") and len(url) > len("file://"):
        path = url[len("file://"):]
        if re.match(r"/[A-Za-z]:[/\\]", path):      # file:///C:/x on Windows -> C:/x
            path = path[1:]
        return LocalBlobs(path)
    if url.startswith("s3://") and len(url) > len("s3://"):
        bucket, _, prefix = url[len("s3://"):].partition("/")
        return S3Blobs(bucket, prefix)
    raise ValueError(f"unknown blob store URL {url!r}: use file:///<folder> or s3://<bucket>/<prefix>")
