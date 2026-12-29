"""The document index: Amazon S3 Vectors, keyword and vector search with access filters (ADR-0041).

    index = open_index("adventureworks", embedder)         # the bucket named by DOC_INDEX_BUCKET
    index.sync(chunks)                                     # the deploy; an upload syncs its own part
    found = index.retrieve("Which road frame is the lightest?", k=5, scope=SearchScope(readers={"sales"}))

S3 Vectors is AWS's serverless vector store: no server, nothing to pay while nobody asks. The order of
the steps, the fusion and the access rules are in ``doc_search``.

* **One index, many parts.** Each part has one owner: ``CATALOGUE`` (the product's own sources, written
  by the deploy) and one part per uploaded document (written by the upload pipeline). ``sync`` makes one
  part hold exactly the chunks given and never touches another part, so two writers cannot undo each
  other's work.
* **Only what changed is embedded.** A row keeps its text's hash. A changed stamp (what the chunk is
  about, who may read it) is written again with the vector it has.
* **Not one transaction.** New rows are written before old ones are deleted, so during a sync a reader
  can see both for a moment, never neither.
* **Filters run in the service, before ranking** (``_filter``). What comes back is checked once more in
  code (``can_read``), so one wrong filter cannot show a restricted chunk.
* **One index per embedding model** (``index_name``): vectors of two models cannot be compared. A new
  model gets a new index, and the old one stays for the version that uses it.
* **Any thread.** The AWS client may be shared. The searches of one question run at the same time.

``client`` is boto3's ``s3vectors``, or ``vectors_memory.MemoryVectors``: the same calls in memory, for
tests and for the offline demo. One contract test runs on both (``tests/data/test_doc_index_contract.py``).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from agentic_reporting.data.doc_search import (
    CANDIDATES,
    EVERYONE,
    NOBODY,
    RRF_K,
    Found,
    Hit,
    Retrieval,
    SearchScope,
    all_queries,
    can_read,
    embed_plan,
    embed_queries,
    plan_sync,
    query_words,
    readers_of,
    retrieve,
    rrf,
    stamp_of,
)
from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.embeddings import Embedder

__all__ = ["CANDIDATES", "CATALOGUE", "EVERYONE", "RRF_K", "DocIndex", "Hit", "Retrieval", "SearchScope",
           "can_read", "index_name", "memory_index", "open_index", "rrf"]

MEMORY = "memory"
CATALOGUE = "catalogue"               # the part the deploy writes: descriptions, promotions, data notes
SETTINGS = {
    "dataType": "float32", "distanceMetric": "cosine",
    "metadataConfiguration": {
        "nonFilterableMetadataKeys": ["body", "title", "hash", "stamp"],
        "textSearchConfigurations": [{"metadataKey": "body", "language": "en"}]}}
PUT_LIMIT, GET_LIMIT = 500, 100       # rows per call; the service's own limits
FILTER_VALUES = 90                    # the service takes 100 values in one filter; a few are for readers
QUERY_CHARS = 1024
ABOUT_BYTES = 1500                    # the service allows 2,048 bytes of filterable metadata per row
_NAME_RE = re.compile(r"[a-z][a-z0-9_-]{0,30}")


def index_name(name: str, embedder: Embedder) -> str:
    """The index for one source database and one embedding model."""
    if not _NAME_RE.fullmatch(name):
        raise ValueError(f"index name {name!r}: use 1 to 31 of a-z, 0-9, _ and -, starting with a letter")
    model = f"{embedder.model_id}/{embedder.dim}"
    readable = re.sub(r"[^a-z0-9]+", "-", embedder.model_id.lower())[:16].strip("-")
    return f"docs-{name.replace('_', '-')}-{readable}-{hashlib.sha256(model.encode()).hexdigest()[:8]}"


def memory_index(embedder: Embedder, client: Any = None) -> DocIndex:
    """An index in this process: for tests, the offline evals and the fake provider."""
    from agentic_reporting.data.vectors_memory import MemoryVectors
    return DocIndex(client or MemoryVectors(), MEMORY, index_name("memory", embedder), embedder)


def open_index(name: str, embedder: Embedder) -> DocIndex:
    """The shared index in the bucket ``DOC_INDEX_BUCKET``. With no bucket named, only the fake embedder
    gets an index in memory: a real one would pay to embed every document in every process."""
    bucket = os.environ.get("DOC_INDEX_BUCKET")
    if bucket:
        from agentic_reporting.core.aws_clients import s3_vectors
        return DocIndex(s3_vectors(), bucket, index_name(name, embedder), embedder)
    if embedder.model_id.startswith("fake"):
        return memory_index(embedder)
    raise RuntimeError(f"DOC_INDEX_BUCKET is not set: name the S3 Vectors bucket that holds the documents "
                       f"embedded with {embedder.model_id}")


def _filter(scope: SearchScope) -> dict[str, Any]:
    """``scope`` as the service's filter: the same rules as ``doc_search.can_read``."""
    groups = {EVERYONE} | set(scope.readers or ()) - {NOBODY}
    parts: list[dict[str, Any]] = [{"readers": {"$in": sorted(groups)}}]
    if scope.only is not None:
        parts.append({"id": {"$in": sorted(scope.only)}})
    if scope.entities:
        about = sorted(f"{column}={value}" for column, values in scope.entities.items() for value in values)
        parts.append({"about": {"$in": about or [NOBODY]}})
    if sum(len(next(iter(part.values()))["$in"]) for part in parts) > FILTER_VALUES + len(groups):
        raise ValueError(f"a search may name at most {FILTER_VALUES} chunks and values")
    return parts[0] if len(parts) == 1 else {"$and": parts}


def _about(chunk: Chunk) -> list[str]:
    """What an entity filter can match: the values the chunk is about, then the ones it names, as many
    as fit. A text that names some fifty products keeps the first ones; the filter is a hint."""
    values = [f"{column}={value}" for column, value in sorted(chunk.entities.items())]
    for column, named in sorted((chunk.meta.get("mentions") or {}).items()):
        values += [f"{column}={value}" for value in sorted(named)]
    kept, room = [], ABOUT_BYTES
    for value in dict.fromkeys(values):
        room -= len(value.encode()) + 4                 # quotes and a comma
        if room < 0:
            break
        kept.append(value)
    return kept


def _row(chunk: Chunk, vector: list[float], part: str) -> dict[str, Any]:
    about = _about(chunk)
    return {"key": chunk.id, "data": {"float32": vector},
            "metadata": {"id": chunk.id, "part": part, "source": chunk.source, "readers": readers_of(chunk),
                         **({"about": about} if about else {}),       # the service refuses an empty list
                         "body": chunk.body, "title": chunk.title, "hash": chunk.hash,
                         "stamp": stamp_of(chunk)}}


def _chunk(key: str, metadata: dict[str, Any]) -> Chunk:
    stamp = json.loads(metadata["stamp"])
    title = metadata["title"]
    return Chunk(key, metadata["source"], title, metadata["body"][len(title) + 2:],     # "title. text"
                 stamp["entities"], stamp["meta"])


def _batches(items: list[Any], size: int) -> Iterator[list[Any]]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


class DocIndex:
    def __init__(self, client: Any, bucket: str, name: str, embedder: Embedder) -> None:
        self.client, self.bucket, self.name, self.embedder = client, bucket, name, embedder
        self._where = {"vectorBucketName": bucket, "indexName": name}
        self._lock = threading.RLock()        # for an embedder that cannot tell one call's cost

    @property
    def in_memory(self) -> bool:
        """True for the stand-in: it starts empty in every process."""
        return self.bucket == MEMORY

    # --- writing --------------------------------------------------------------------------------

    def sync(self, chunks: list[Chunk], part: str = CATALOGUE) -> dict[str, Any]:
        """Make ``part`` hold exactly ``chunks``. Unchanged text is never embedded again."""
        rows = self._rows()
        taken = sorted({c.id for c in chunks} & {key for key, data in rows if data["part"] != part})
        if taken:
            raise ValueError(f"chunk ids already used by another part of the index: {taken[:5]}")
        have = {key: (data["hash"], data["stamp"]) for key, data in rows if data["part"] == part}
        plan = plan_sync(chunks, have)
        vectors, stats = embed_plan(plan, self.embedder)
        new = [_row(c, v, part) for c, v in zip(plan.to_embed, vectors, strict=True)]
        kept = self._vectors([c.id for c in plan.restamped])
        for batch in _batches(new + [_row(c, kept[c.id], part) for c in plan.restamped], PUT_LIMIT):
            self.client.put_vectors(**self._where, vectors=batch)
        for batch in _batches(plan.gone, PUT_LIMIT):
            self.client.delete_vectors(**self._where, keys=batch)
        return stats

    def _vectors(self, keys: list[str]) -> dict[str, list[float]]:
        out: dict[str, list[float]] = {}
        for batch in _batches(keys, GET_LIMIT):
            found = self.client.get_vectors(**self._where, keys=batch, returnData=True)
            out |= {row["key"]: row["data"]["float32"] for row in found["vectors"]}
        return out

    # --- reading --------------------------------------------------------------------------------

    def _rows(self) -> list[tuple[str, dict[str, Any]]]:
        """Every row's key and metadata."""
        rows: list[tuple[str, dict[str, Any]]] = []
        more: dict[str, str] = {}
        while True:
            page = self.client.list_vectors(**self._where, returnMetadata=True, **more)
            rows += [(row["key"], row["metadata"]) for row in page["vectors"]]
            if not page.get("nextToken"):
                return rows
            more = {"nextToken": page["nextToken"]}

    def chunks(self, part: str | None = None) -> list[Chunk]:
        """Every chunk, or one part's, by id. Reads the whole index: for writers and checks, never
        for a question."""
        return sorted((_chunk(key, data) for key, data in self._rows() if part in (None, data["part"])),
                      key=lambda chunk: chunk.id)

    def parts(self) -> dict[str, int]:
        """How many chunks each part holds."""
        counts: dict[str, int] = {}
        for _, data in self._rows():
            counts[data["part"]] = counts.get(data["part"], 0) + 1
        return counts

    def keyword(self, question: str, scope: SearchScope | None = None) -> list[Found]:
        """The chunks that share a word with the question, by BM25 (English word stems)."""
        words = " ".join(query_words(question))[:QUERY_CHARS]
        if not words:
            return []
        return self._query(scope, queryTexts=[{"metadataKey": "body", "text": words}])

    def vector(self, vector: list[float], scope: SearchScope | None = None) -> list[Found]:
        """The chunks nearest in meaning, equally near ones by id (the service returns those in any order).
        A zero vector has no direction: nothing is near it."""
        if not any(vector):
            return []
        found = self._query(scope, queryVector={"float32": vector}, returnDistance=True)
        return sorted(found, key=lambda hit: (-round(hit.cosine, 4), hit.chunk.id))

    def _query(self, scope: SearchScope | None, **search: Any) -> list[Found]:
        scope = scope or SearchScope()
        answer = self.client.query_vectors(**self._where, topK=CANDIDATES, returnMetadata=True,
                                           filter=_filter(scope), **search)
        found = [Found(_chunk(row["key"], row["metadata"]), 1 - row.get("distance", 1.0))
                 for row in answer["vectors"]]
        return [hit for hit in found if can_read(hit.chunk, scope.readers)]

    def search(self, queries: list[str], vectors: list[list[float]], scope: SearchScope) -> list[list[Found]]:
        """Two ranked lists per query, keyword then vector, all asked for at the same time."""
        with ThreadPoolExecutor(max_workers=2 * len(queries)) as pool:
            asked = []
            for query, vector in zip(queries, vectors, strict=True):
                asked += [pool.submit(self.keyword, query, scope), pool.submit(self.vector, vector, scope)]
            return [answer.result() for answer in asked]

    def retrieve(self, question: str, k: int = 5, scope: SearchScope | None = None,
                 extra_queries: list[str] | None = None) -> Retrieval:
        """The top ``k`` chunks for a caller. ``scope``: which chunks may be searched; with none, the
        chunks open to everybody. ``extra_queries``: more lists for the fusion."""
        return retrieve(self, lambda queries: embed_queries(self.embedder, queries, self._lock),
                        all_queries(question, extra_queries), k, scope or SearchScope())
