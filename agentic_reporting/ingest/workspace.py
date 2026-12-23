"""Where the pipeline keeps its work: one store, fixed keys, and a write that can lose a race.

    store = open_store("s3://aref-dev-artifacts-123/docs")     # or a folder on a laptop
    store.put_if("index/docs_index.sqlite", data, "application/vnd.sqlite3", tag=old_tag)

Everything a layer produces is a file under one prefix (ADR-0038):

    records/<doc>.json              one record per document: hash, status, counts, cost
    work/<doc>/<sha12>/...          this version's steps: parsed.json, described.json, claim.json
    images/<sha>.png                every picture, once, whatever document it came from
    captions/...  reads/...         what the vision model said, by picture hash (``describe``)
    chunks/<doc>.jsonl              the document's chunks that passed the checks (what is indexed)
    quarantine/<doc>.jsonl          the ones that failed, each with its reason (never indexed)
    graph/<doc>.jsonl               chunk -> product links, for the knowledge graph (not loaded yet)
    index/docs_index.sqlite         the index the chat reads; its meta table says what is in it

No database table: a step's result is a file named after the content's hash, so running a step
twice writes the same file, and a retry continues where the last attempt stopped.

**The one race.** Two files can land at once, and both runs end by replacing the index.
``put_if`` writes only if the object is still the one the writer read (S3 ``If-Match`` on its
ETag; ``If-None-Match: *`` for "only if absent"). The loser reads the winner's index and adds
its own chunks. Nothing is locked and nothing waits.
"""

from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Any, Protocol

from agentic_reporting.blobs import LocalBlobs, S3Blobs, check_key
from agentic_reporting.documents import Chunk
from agentic_reporting.ingest.model import Quarantined, sha256

INDEX_KEY = "index/docs_index.sqlite"
JSON = "application/json"
JSONL = "application/x-ndjson"


class Store(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> str: ...
    def get(self, key: str) -> bytes | None: ...
    def exists(self, key: str) -> bool: ...
    def keys(self, prefix: str = "") -> list[str]: ...
    def get_with_tag(self, key: str) -> tuple[bytes, str] | None: ...
    def put_if(self, key: str, data: bytes, content_type: str, *, tag: str | None) -> bool: ...
    def delete(self, key: str) -> None: ...


class LocalStore(LocalBlobs):
    """A folder. The tag of a file is the hash of its bytes; one lock makes ``put_if`` atomic
    inside a process (tests, a laptop run). Not safe across processes: that is S3's job."""

    _lock = threading.Lock()

    def get_with_tag(self, key: str) -> tuple[bytes, str] | None:
        data = self.get(key)
        return None if data is None else (data, sha256(data))

    def put_if(self, key: str, data: bytes, content_type: str, *, tag: str | None) -> bool:
        with self._lock:
            current = self.get(key)
            if (current is None) != (tag is None) or (current is not None and sha256(current) != tag):
                return False
            self.put(key, data, content_type)
            return True

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


class S3Store(S3Blobs):
    """One S3 prefix. The tag is the object's ETag; S3 itself refuses a write that lost."""

    def get_with_tag(self, key: str) -> tuple[bytes, str] | None:
        try:
            out = self.client.get_object(Bucket=self.bucket, Key=self.prefix + check_key(key))
        except self.client.exceptions.NoSuchKey:
            return None
        return out["Body"].read(), out["ETag"]

    def put_if(self, key: str, data: bytes, content_type: str, *, tag: str | None) -> bool:
        from botocore.exceptions import ClientError
        cond = {"IfNoneMatch": "*"} if tag is None else {"IfMatch": tag}
        try:
            self.client.put_object(Bucket=self.bucket, Key=self.prefix + check_key(key), Body=data,
                                   ContentType=content_type, **cond)
        except ClientError as e:
            # If-Match on an object deleted since it was read: S3 says NoSuchKey (404). The
            # writer lost all the same: it reads again and decides again.
            if e.response.get("Error", {}).get("Code") in (
                    "PreconditionFailed", "ConditionalRequestConflict", "412", "409",
                    "NoSuchKey", "404"):
                return False
            raise
        return True

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=self.prefix + check_key(key))


def open_store(url: str) -> Store:
    """``s3://bucket/prefix``, ``file:///folder`` or a folder path."""
    if url.startswith("s3://"):
        bucket, _, prefix = url[len("s3://"):].partition("/")
        return S3Store(bucket, prefix)
    path = url[len("file://"):] if url.startswith("file://") else url
    if re.match(r"/[A-Za-z]:[/\\]", path):          # file:///C:/x on Windows -> C:/x
        path = path[1:]
    return LocalStore(Path(path))


# --- keys -----------------------------------------------------------------------------------

_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,127}")


def check_doc_id(doc_id: str) -> str:
    if not _ID.fullmatch(doc_id):
        raise ValueError(f"bad document id {doc_id!r}")
    return doc_id


def work_key(doc_id: str, sha: str, name: str) -> str:
    return f"work/{check_doc_id(doc_id)}/{sha[:12]}/{name}"


def record_key(doc_id: str) -> str:
    return f"records/{check_doc_id(doc_id)}.json"


def image_key(image: str) -> str:
    return f"images/{image}.png"


def chunks_key(doc_id: str) -> str:
    return f"chunks/{check_doc_id(doc_id)}.jsonl"


def quarantine_key(doc_id: str) -> str:
    return f"quarantine/{check_doc_id(doc_id)}.jsonl"


def graph_key(doc_id: str) -> str:
    return f"graph/{check_doc_id(doc_id)}.jsonl"


# --- small typed reads and writes -------------------------------------------------------------

def put_json(store: Store, key: str, obj: Any) -> None:
    store.put(key, json.dumps(obj, sort_keys=True, ensure_ascii=False, indent=1).encode("utf-8"), JSON)


def get_json(store: Store, key: str) -> Any | None:
    raw = store.get(key)
    return None if raw is None else json.loads(raw)


def chunk_to_dict(c: Chunk) -> dict[str, Any]:
    return asdict(c)


def chunk_from_dict(d: dict[str, Any]) -> Chunk:
    return Chunk(id=d["id"], source=d["source"], title=d["title"], text=d["text"],
                 entities=dict(d.get("entities") or {}), meta=dict(d.get("meta") or {}))


def put_chunks(store: Store, key: str, chunks: list[Chunk]) -> None:
    lines = [json.dumps(chunk_to_dict(c), sort_keys=True, ensure_ascii=False) for c in chunks]
    store.put(key, ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8"), JSONL)


def get_chunks(store: Store, key: str) -> list[Chunk]:
    raw = store.get(key)
    if not raw:
        return []
    return [chunk_from_dict(json.loads(line)) for line in raw.decode("utf-8").splitlines() if line]


def put_quarantine(store: Store, key: str, items: list[Quarantined]) -> None:
    lines = [q.model_dump_json() for q in items]
    store.put(key, ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8"), JSONL)


def get_quarantine(store: Store, key: str) -> list[Quarantined]:
    raw = store.get(key)
    if not raw:
        return []
    return [Quarantined.model_validate_json(line) for line in raw.decode("utf-8").splitlines() if line]


def default_url() -> str:
    """``$INGEST_STORE``; else the artifacts bucket's ``docs`` prefix; else a local folder."""
    if os.environ.get("INGEST_STORE"):
        return os.environ["INGEST_STORE"]
    if os.environ.get("ARTIFACTS_BUCKET"):
        return f"s3://{os.environ['ARTIFACTS_BUCKET']}/docs"
    return str(Path(".agentic_reporting") / "ingest")
