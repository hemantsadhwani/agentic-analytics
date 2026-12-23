"""The chat's view of ingested documents: rows adopted from the index the pipeline keeps in S3.

    docs = RemoteDocs(baked_docs, IndexCache("aref-dev-artifacts-123", "docs/index/docs_index.sqlite",
                                             Path("/tmp/docs_index")))
    docs.current()      # the documents route for this request

Two indexes, two owners (ADR-0038):

* **The image's index** holds the product's own sources (descriptions, promotions, data notes).
  It is built at deploy and is always as new as the code.
* **The documents' index** in S3 holds the chunks of uploaded files. The ingestion pipeline
  replaces it whenever a file lands.

The chat searches ONE index, so the service copies the documents' rows, vectors included, into
its own index (``DocIndex.adopt``). Nothing is embedded at question time beyond the question.

* **Cold start:** the first request asks S3 for the object. No object, or no right to read it
  (ingestion is switched off in this environment): the chat is exactly what it was before.
* **Later:** at most once every ``check_seconds`` a HEAD asks for the ETag. A new ETag means a
  new upload was indexed: download, adopt, done. A file that was deleted leaves the index at the
  next check.
* **Anything fails** (S3, a broken file, another embedding model): the chat keeps the rows it
  has, and health says why. An old document index is still a correct index of its own files.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentic_reporting import jsonlines

# Our own copies of two names from ``agentic_reporting.ingest`` (a test proves they are equal):
# the chat must not import the pipeline's package, which needs libraries the chat's zip lacks.
SOURCE = "doc"
INDEX_KEY = "index/docs_index.sqlite"
MISSING = {"404", "NoSuchKey", "NotFound"}
CLOSED = {"403", "AccessDenied"}          # no right to read it: ingestion is off here
DEFAULT_PREFIX = "docs/"


def _code(exc: Exception) -> str:
    return str((getattr(exc, "response", None) or {}).get("Error", {}).get("Code", ""))


@dataclass(frozen=True)
class CheckSchedule:
    """How often the cache asks S3 for the object's ETag, and the clock that measures it."""

    every_seconds: float = 300.0
    clock: Callable[[], float] = time.monotonic


EVERY_FIVE_MINUTES = CheckSchedule()


class IndexCache:
    """One S3 object, copied to a local folder under its ETag's name. ``current()`` returns
    ``(path, etag)``, or None when there is no object to read."""

    def __init__(self, bucket: str, key: str, folder: Path, client: Any = None,
                 schedule: CheckSchedule = EVERY_FIVE_MINUTES) -> None:
        self.bucket, self.key, self.folder = bucket, key, Path(folder)
        self.check_seconds, self.clock = schedule.every_seconds, schedule.clock
        self._client = client
        self.etag: str | None = None
        self.path: Path | None = None
        self.checked_at: float | None = None
        self.downloads = 0
        self.state = "not checked"            # also the one thing logged, and only when it changes

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3
            self._client = boto3.client("s3")
        return self._client

    def _say(self, state: str) -> None:
        if state != self.state:
            jsonlines.emit({"event": "document_index", "status": state,
                            "source": f"s3://{self.bucket}/{self.key}"})
        self.state = state

    def current(self) -> tuple[Path, str] | None:
        now = self.clock()
        if self.checked_at is None or now - self.checked_at >= self.check_seconds:
            self.checked_at = now
            self._check()
        return (self.path, self.etag) if self.path and self.etag else None

    def _check(self) -> None:
        try:
            head = self.client.head_object(Bucket=self.bucket, Key=self.key)
        except Exception as exc:  # noqa: BLE001  any failure: keep what we have, say why once
            code = _code(exc)
            if code in MISSING or code in CLOSED:
                if self.path is not None:
                    self.path.unlink(missing_ok=True)     # its rows were copied out; not kept
                self.etag, self.path = None, None
                self._say("no index" if code in MISSING else "not readable")
            else:
                self._say(f"check failed: {code or type(exc).__name__}")
            return
        if head.get("ETag") == self.etag:
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            obj = self.client.get_object(Bucket=self.bucket, Key=self.key)
            etag = str(obj.get("ETag", ""))
            name = "".join(c for c in etag if c.isalnum())[:40] or "index"
            path = self.folder / f"{name}.sqlite"
            part = path.with_name(path.name + ".part")
            part.write_bytes(obj["Body"].read())
            os.replace(part, path)
        except Exception as exc:  # noqa: BLE001
            self._say(f"download failed: {_code(exc) or type(exc).__name__}")
            return
        old = self.path
        self.etag, self.path = etag, path
        self.downloads += 1
        self._say(f"downloaded {etag}")
        if old is not None and old != path:
            old.unlink(missing_ok=True)       # the rows were copied out of it; nobody holds it open

    def status(self) -> dict[str, Any]:
        ago = None if self.checked_at is None else round(self.clock() - self.checked_at)
        return {"source": f"s3://{self.bucket}/{self.key}", "state": self.state, "etag": self.etag,
                "checked_seconds_ago": ago, "downloads": self.downloads}


class RemoteDocs:
    """The documents route with the uploaded files' rows kept in step with S3."""

    def __init__(self, baked: Any, cache: IndexCache) -> None:
        self.baked, self.cache = baked, cache
        self.adopted: str | None = None       # the ETag whose rows the local index holds
        self.rows = 0
        self.error: str | None = None
        self.cleaned = False                  # leftovers looked for once, see _remove_leftovers

    def current(self) -> Any:
        docs = self.baked
        if docs is None or getattr(docs, "index", None) is None:
            return docs                       # no documents route here: nothing to add to
        got = self.cache.current()
        etag = got[1] if got else None
        if etag == self.adopted:
            if self.cache.state == "no index" and getattr(docs.index, "shared", False) and not self.cleaned:
                self._remove_leftovers(docs)
            return docs
        try:
            if got is None:
                docs.index.drop_source(SOURCE)
                self.rows = 0
            else:
                self.rows = docs.index.adopt(got[0], SOURCE)["rows"]
            docs.chunks = docs.index.chunks()
            self.adopted, self.error = etag, None
        except Exception as exc:  # noqa: BLE001  a bad index file must not take the chat down
            self.error = f"{type(exc).__name__}: {exc}"[:200]
            self.adopted = etag               # do not try this same file again on every question
            jsonlines.emit({"event": "document_index", "status": "adopt failed", "error": self.error})
        return docs

    def _remove_leftovers(self, docs: Any) -> None:
        """A shared index (Postgres) can still hold uploaded rows that no file holds any more: the
        last document was deleted while no copy of the service was running to notice."""
        try:
            if docs.index.drop_source(SOURCE):
                docs.chunks = docs.index.chunks()
            self.cleaned = True
        except Exception as exc:  # noqa: BLE001  asked again at the next question; the chat goes on
            self.error = f"{type(exc).__name__}: {exc}"[:200]
            jsonlines.emit({"event": "document_index", "status": "clean-up failed", "error": self.error})

    def status(self) -> dict[str, Any]:
        return {**self.cache.status(), "rows": self.rows, "adopted": self.adopted,
                "error": self.error}


def from_env(baked: Any) -> RemoteDocs | None:
    """``ARTIFACTS_BUCKET`` set: the documents' index is ``docs/index/docs_index.sqlite`` there
    (``DOCS_PREFIX`` moves it). No bucket: None, and the chat reads its own index only."""
    bucket = os.environ.get("ARTIFACTS_BUCKET")
    if not bucket or baked is None:
        return None
    prefix = os.environ.get("DOCS_PREFIX", DEFAULT_PREFIX)
    return RemoteDocs(baked, IndexCache(
        bucket, prefix + INDEX_KEY, Path(os.environ.get("DOCS_INDEX_LOCAL", "/tmp/docs_index")),
        schedule=CheckSchedule(float(os.environ.get("DOCS_INDEX_CHECK_SECONDS", "300")))))
