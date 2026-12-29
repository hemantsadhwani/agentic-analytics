"""Where the pipeline keeps its files: a folder, or one S3 bucket. Two safe writes on top of ``blobs``.

``write_new``  writes only if the key does not exist (raw files and their records);
``swap``       replaces a file only if nobody changed it since it was read (the one pointer).

S3 does both itself (``If-None-Match`` and ``If-Match``). A folder does it with one lock, so it is
right for one process at a time: tests and a laptop, never two computers.
"""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any, Protocol

from agentic_reporting.core.blobs import LocalBlobs, S3Blobs, check_key

BYTES = "application/octet-stream"
_FOLDER_LOCK = threading.RLock()
_LOST_THE_RACE = ("PreconditionFailed", "ConditionalRequestConflict", "412", "409")


class Store(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> str: ...
    def get(self, key: str) -> bytes | None: ...
    def exists(self, key: str) -> bool: ...
    def keys(self, prefix: str = "") -> list[str]: ...
    def size(self, key: str) -> int: ...
    def stamp(self, key: str) -> str: ...
    def write_new(self, key: str, data: bytes) -> bool: ...
    def read_tagged(self, key: str) -> tuple[bytes | None, str]: ...
    def swap(self, key: str, data: bytes, tag: str) -> bool: ...


class FolderStore(LocalBlobs):
    """A folder on this computer."""

    def put(self, key: str, data: bytes, content_type: str = BYTES) -> str:
        with _FOLDER_LOCK:
            return super().put(key, data, content_type)

    def get(self, key: str) -> bytes | None:
        with _FOLDER_LOCK:
            return super().get(key)

    def size(self, key: str) -> int:
        return self._path(key).stat().st_size

    def stamp(self, key: str) -> str:
        """Changes each time the file is written, also with the same bytes."""
        found = self._path(key).stat()
        return f"{found.st_mtime_ns}-{found.st_size}"

    def write_new(self, key: str, data: bytes) -> bool:
        with _FOLDER_LOCK:
            if self.exists(key):
                return False
            self.put(key, data)
            return True

    def read_tagged(self, key: str) -> tuple[bytes | None, str]:
        data = self.get(key)
        return data, "" if data is None else hashlib.sha256(data).hexdigest()

    def swap(self, key: str, data: bytes, tag: str) -> bool:
        with _FOLDER_LOCK:
            if self.read_tagged(key)[1] != tag:
                return False
            self.put(key, data)
            return True


class BucketStore(S3Blobs):
    """One S3 bucket. A tag is the object's ETag; an empty tag means the object does not exist."""

    def put(self, key: str, data: bytes, content_type: str = BYTES) -> str:
        return super().put(key, data, content_type)

    def size(self, key: str) -> int:
        head = self.client.head_object(Bucket=self.bucket, Key=self.prefix + check_key(key))
        return int(head["ContentLength"])

    def stamp(self, key: str) -> str:
        """Changes each time the object is written, also with the same bytes. The product's bucket keeps
        versions, so S3 gives each write its own id; without versions the time counts, in whole seconds."""
        head = self.client.head_object(Bucket=self.bucket, Key=self.prefix + check_key(key))
        return str(head.get("VersionId") or f"{head['ETag']}-{head['LastModified'].isoformat()}")

    def _put_if(self, key: str, data: bytes, condition: dict[str, str]) -> bool:
        from botocore.exceptions import ClientError
        try:
            self.client.put_object(Bucket=self.bucket, Key=self.prefix + check_key(key), Body=data,
                                   ContentType=BYTES, **condition)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in _LOST_THE_RACE:
                return False
            raise
        return True

    def write_new(self, key: str, data: bytes) -> bool:
        return self._put_if(key, data, {"IfNoneMatch": "*"})

    def read_tagged(self, key: str) -> tuple[bytes | None, str]:
        try:
            answer = self.client.get_object(Bucket=self.bucket, Key=self.prefix + check_key(key))
        except self.client.exceptions.NoSuchKey:
            return None, ""
        return answer["Body"].read(), str(answer["ETag"])

    def swap(self, key: str, data: bytes, tag: str) -> bool:
        return self._put_if(key, data, {"IfMatch": tag} if tag else {"IfNoneMatch": "*"})


def open_store(url: str) -> Store:
    """``s3://bucket`` or a folder path."""
    if url.startswith("s3://"):
        bucket, _, prefix = url[len("s3://"):].partition("/")
        return BucketStore(bucket, prefix)
    return FolderStore(Path(url))


def put_json(store: Store, key: str, record: dict[str, Any]) -> None:
    """One JSON line, so Athena can read the file as a row."""
    store.put(key, json_line(record), "application/json")


def json_line(record: dict[str, Any]) -> bytes:
    return (json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def get_json(store: Store, key: str) -> dict[str, Any] | None:
    data = store.get(key)
    return None if data is None else json.loads(data)
