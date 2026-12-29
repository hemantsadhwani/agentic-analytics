"""The forecast store in the cloud: one SQLite file in S3, copied to /tmp, refreshed when it changes.

    cache = StoreCache(S3Object("aref-dev-artifacts-123", "forecast/forecast_store.sqlite"),
                       Path("/tmp/forecast/forecast_store.sqlite"))
    path = cache.current()       # a local file to open read-only, or None: no store yet

The pipeline Lambda writes ``s3://<artifacts>/forecast/forecast_store.sqlite`` (ADR-0023).
A Lambda that answers forecast questions keeps a copy in ``/tmp``:

* **Cold start:** the first ``current()`` downloads the file.
* **Later:** at most once every ``check_seconds`` (default 300) it asks S3 for the object's
  ETag with a HEAD request. A HEAD moves no data. A new ETag means a new pipeline run, so it
  downloads the new file to a temporary name and renames it into place. A reader that opened
  the old file keeps reading the old file; the next call opens the new one.
* **No object yet:** ``None``. The chat then answers forecast questions "unavailable",
  exactly as it does on a laptop with no store.
* **S3 cannot be reached, or the download fails:** it keeps the copy it has, and logs why.
  An old store is still a correct answer for its own run, and every answer names its run.

Why not check on every question? A HEAD costs a round trip (about 20 ms) and a request
charge. A new store lands once a month. Five minutes of delay is nothing; a HEAD per
question is waste.

Why record the ETag of the GET, not of the HEAD? A new file could land between the two.
The GET's ETag belongs to the bytes we actually saved.

``boto3`` is imported only when no client is given, so tests and laptops never need it.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentic_reporting.core import jsonlines

MISSING = {"404", "NoSuchKey", "NotFound"}
CHUNK = 1 << 20


def error_code(exc: Exception) -> str:
    """The S3 error code of a botocore ``ClientError`` (``"404"``, ``"AccessDenied"``), else ""."""
    return str((getattr(exc, "response", None) or {}).get("Error", {}).get("Code", ""))


def log(rec: dict[str, Any]) -> None:
    jsonlines.emit({"event": "forecast_store", **rec})


@dataclass(frozen=True)
class S3Object:
    """One object in S3: its bucket and its key."""

    bucket: str
    key: str


class StoreCache:
    def __init__(self, remote: S3Object, local: Path, client: Any = None,
                 check_seconds: float = 300.0, clock: Callable[[], float] = time.monotonic) -> None:
        self.bucket, self.key, self.local = remote.bucket, remote.key, Path(local)
        self.check_seconds, self.clock = check_seconds, clock
        self._client = client
        self.etag: str | None = None          # the ETag of the copy in /tmp; None: no copy
        self.checked_at: float | None = None
        self.downloads = 0
        self.last_error: str | None = None

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3
            self._client = boto3.client("s3")
        return self._client

    @property
    def source(self) -> str:
        return f"s3://{self.bucket}/{self.key}"

    def current(self) -> Path | None:
        """The local copy to read, refreshed if S3 has a new one and the check is due."""
        now = self.clock()
        if self.checked_at is not None and now - self.checked_at < self.check_seconds:
            return self.local if self.etag else None
        self.checked_at = now
        try:
            head = self.client.head_object(Bucket=self.bucket, Key=self.key)
        except Exception as exc:  # noqa: BLE001  any failure: keep what we have, say why
            if error_code(exc) in MISSING:
                if self.etag:
                    log({"status": "removed", "source": self.source})
                self.etag, self.last_error = None, None
                return None
            self.last_error = f"head failed: {error_code(exc) or type(exc).__name__}"
            log({"status": "check_failed", "source": self.source, "error": self.last_error})
            return self.local if self.etag else None
        if head.get("ETag") != self.etag:
            self._download()
        return self.local if self.etag else None

    def _download(self) -> None:
        """GET to ``<file>.part``, then rename: a reader never sees half a file."""
        part = self.local.with_name(self.local.name + ".part")
        try:
            self.local.parent.mkdir(parents=True, exist_ok=True)
            obj = self.client.get_object(Bucket=self.bucket, Key=self.key)
            with part.open("wb") as fh:
                for chunk in iter(lambda: obj["Body"].read(CHUNK), b""):
                    fh.write(chunk)
            os.replace(part, self.local)
        except Exception as exc:  # noqa: BLE001
            part.unlink(missing_ok=True)
            self.last_error = f"download failed: {error_code(exc) or type(exc).__name__}"
            log({"status": "download_failed", "source": self.source, "error": self.last_error})
            return
        self.etag, self.last_error = obj.get("ETag"), None
        self.downloads += 1
        log({"status": "downloaded", "source": self.source, "etag": self.etag,
             "bytes": self.local.stat().st_size})

    def status(self) -> dict[str, Any]:
        """For the health endpoint: where the store comes from and what we hold. No S3 call."""
        ago = None if self.checked_at is None else round(self.clock() - self.checked_at)
        return {"source": self.source, "have_copy": bool(self.etag), "etag": self.etag,
                "checked_seconds_ago": ago, "downloads": self.downloads, "error": self.last_error}
