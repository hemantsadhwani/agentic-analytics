"""Files: published reports, previews. A local folder, or S3 in the cloud (ADR-0020).

    from agentic_reporting.blobs import open_blobs
    blobs = open_blobs()                         # $BLOB_STORE, else .agentic_reporting/blobs
    where = blobs.put("reports/2026-11/mbr.html", html_bytes, "text/html")

URL forms: ``file:///path/to/folder`` or ``s3://bucket/optional/prefix``.

A key is a relative path with forward slashes, made of ``[A-Za-z0-9._-]`` segments. ``..``,
``.``, a leading slash, a backslash and a drive letter are all refused, so a key can never
point outside the folder or the prefix.

Two writes are safe when somebody else writes at the same moment (the learned names, ADR-0046):
``put_new`` never replaces a file, and ``replace`` writes only over the content the caller read.
In S3 both are one conditional write.
"""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path
from typing import Any, Protocol

DEFAULT_ROOT = Path(".agentic_reporting") / "blobs"
_SEGMENT = re.compile(r"[A-Za-z0-9._-]{1,128}")
_SOMEBODY_ELSE_WROTE = ("PreconditionFailed", "ConditionalRequestConflict")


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
    def put_new(self, key: str, data: bytes, content_type: str) -> bool: ...
    def replace(self, key: str, data: bytes, content_type: str, read: bytes | None) -> bool: ...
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

    def put_new(self, key: str, data: bytes, content_type: str) -> bool:
        """Write a file that does not exist yet; False when it does."""
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f"{p.name}.{os.getpid()}-{threading.get_ident()}.tmp-write")
        tmp.write_bytes(data)
        try:
            os.link(tmp, p)      # fails when the file exists, and never shows half a file
            return True
        except FileExistsError:
            return False
        finally:
            tmp.unlink(missing_ok=True)

    def replace(self, key: str, data: bytes, content_type: str, read: bytes | None) -> bool:
        """Write over exactly what the caller ``read`` (None: no file); False when it changed.
        A folder has one user, so this is a check and then a write, not one atomic step."""
        if self.get(key) != read:
            return False
        self.put(key, data, content_type)
        return True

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

    def put_new(self, key: str, data: bytes, content_type: str) -> bool:
        """Write an object that does not exist yet; False when it does."""
        return self._put_if(key, data, content_type, {"IfNoneMatch": "*"})

    def replace(self, key: str, data: bytes, content_type: str, read: bytes | None) -> bool:
        """Write over exactly what the caller ``read`` (None: no object); False when it changed."""
        if read is None:
            return self.put_new(key, data, content_type)
        now = self.client.get_object(Bucket=self.bucket, Key=self.prefix + check_key(key))
        if now["Body"].read() != read:
            return False
        return self._put_if(key, data, content_type, {"IfMatch": now["ETag"]})

    def _put_if(self, key: str, data: bytes, content_type: str, condition: dict[str, str]) -> bool:
        from botocore.exceptions import ClientError
        try:
            self.client.put_object(Bucket=self.bucket, Key=self.prefix + check_key(key), Body=data,
                                   ContentType=content_type, **condition)
            return True
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") in _SOMEBODY_ELSE_WROTE:
                return False
            raise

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
