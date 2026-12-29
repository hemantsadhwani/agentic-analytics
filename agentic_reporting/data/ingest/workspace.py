"""Where the pipeline keeps its work: one store and fixed keys.

    store = open_store("s3://aref-dev-artifacts-123/docs")     # or a folder on a laptop
    store.put(chunks_key("price-list"), data, JSONL)

Everything a layer produces is a file under one prefix (ADR-0038):

    records/<doc>.json              one record per document: hash, status, counts, cost
    work/<doc>/<sha12>/...          this version's steps: parsed.json, described.json, claim.json
    images/<sha>.png                every picture, once, whatever document it came from
    captions/...  reads/...         what the vision model said, by picture hash (``describe``)
    chunks/<doc>.jsonl              the document's chunks that passed the checks (what is indexed)
    quarantine/<doc>.jsonl          the ones that failed, each with its reason (never indexed)
    graph/<doc>.jsonl               chunk -> product links, for the knowledge graph (not loaded yet)

With document screening (ADR-0048) also:

    door/<upload>/...               who sent an upload, its virus verdict, and what the door decided
    screen/<version>/<sha>.json     the paid checks' verdict on a text, so a retry pays nothing twice
    decisions/<doc>.json            what a person released or rejected, by file and by text
    blocked/<sha>.json              a file taken out for good, and its bad texts by hash
    refused/<doc>/<upload>.json     an upload the door refused, under the document's name

No database table: a step's result is a file named after the content's hash, so running a step
twice writes the same file, and a retry continues where the last attempt stopped.

The index the chat searches is not here: it is the S3 Vectors index (``agentic_reporting.data.doc_index``),
and ``indexer.publish`` keeps a document's part of it in step with ``chunks/<doc>.jsonl``.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict
from pathlib import Path
from threading import Lock
from typing import Any, Protocol

from agentic_reporting.core.blobs import LocalBlobs, S3Blobs, check_key
from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.ingest.model import Quarantined

JSON = "application/json"
JSONL = "application/x-ndjson"


class Store(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> str: ...
    def get(self, key: str) -> bytes | None: ...
    def exists(self, key: str) -> bool: ...
    def keys(self, prefix: str = "") -> list[str]: ...
    def delete(self, key: str) -> None: ...


class LocalStore(LocalBlobs):
    """A folder: tests and a laptop run. One thread at a time: on Windows a path that another thread is
    just making can resolve to somewhere else, and the "outside the folder" check then refuses it."""

    def __init__(self, root: str | Path) -> None:
        super().__init__(root)
        self._one_at_a_time = Lock()

    def put(self, key: str, data: bytes, content_type: str) -> str:
        with self._one_at_a_time:
            return super().put(key, data, content_type)

    def get(self, key: str) -> bytes | None:
        with self._one_at_a_time:
            return super().get(key)

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


class S3Store(S3Blobs):
    """One S3 prefix."""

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


def blocked_key(sha: str) -> str:
    """A file that a person took out for good (``decisions.py``): its hash may never land again."""
    return f"blocked/{sha}.json"


def refused_key(doc_id: str, upload: str = "") -> str:
    """One refused upload under the document's name; with no ``upload``, the folder of all of them."""
    return f"refused/{check_doc_id(doc_id)}/{upload}{'.json' if upload else ''}"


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
