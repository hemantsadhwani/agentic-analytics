"""The document index: keyword search + vector search, fused by rank. One SQLite file.

    idx = DocIndex(".agentic_reporting/docs.sqlite", embedder)
    stats = idx.sync(chunks)          # add new, re-embed changed, delete removed; idempotent
    road_frames = {"DimProductSubcategory.EnglishProductSubcategoryName": ["Road Frames"]}
    hits = idx.retrieve("Which road frame is the lightest?", k=5, scope=SearchScope(entities=road_frames))

**Hybrid search.** Keyword search (SQLite FTS5, BM25 ranking, Porter stemming) finds exact
names and codes ("Mountain-200"); vector search (cosine over unit vectors) finds meaning
("lightest frame" ~ "best quality aluminum frame"). Each gives a ranked list of 20; reciprocal
rank fusion scores every chunk ``sum(1 / (60 + rank))`` over the lists it appears in. No model,
no score scaling, deterministic. The index has no reranker (Bedrock serves none in
ap-south-1); ``retrieval.Retriever`` adds one on top, kept only where a measurement shows a gain.

**Entities (the knowledge-graph link)**, found in the question by the value index:

* a named product model or subcategory is a **filter**: only chunks about it are searched
  ("the Mountain-200's battery life" must not be answered from the Taillight's batteries);
* a category word (Bikes, Components, Clothing, Accessories) is **ignored** for retrieval: it
  covers a quarter of the catalogue and is usually just a noun. Measured on the golden set
  (16 Nov): as a filter, "How many bikes does the Hitch Rack carry?" lost the Hitch Rack (an
  accessory); as a third ranked list in the fusion it still lost, because appearing in that
  list added as much as ranking first in a real search, so every mediocre bike outranked a
  chunk that both searches ranked first.

If a filter leaves nothing, it is dropped and the result says so.

**Exact vector search.** Vectors are stored as float32 blobs and compared one by one in plain
Python: about 4 ms at 118 chunks, no extra dependency. ``doc_index_pg.PostgresDocIndex`` is the same
index on Postgres with pgvector, for larger sets (ADR-0040); ``open_index`` picks one. What the
two share (result types, readers, fusion, the search flow) is in ``doc_search``.

**One embedding model per index.** The model id is stored; opening the index with another
embedder rebuilds it, because vectors from different models cannot be compared.

**Stamps and readers.** A chunk's ``meta`` (page, kind, who may read it) is stored as JSON
beside it, outside the hash: a changed stamp is rewritten in place (``restamped``), never
re-embedded. ``meta["readers"]`` limits who sees a chunk: a caller's ``readers`` (its groups)
must share a member with it, or it must say ``"all"``. A chunk with no ``readers`` is open to
everyone (every database chunk). A caller with no groups sees only open and ``"all"`` chunks:
closed by default. The reader filter runs BEFORE ranking, on both lists, so a hidden chunk
never takes a rank; and unlike the entity filter it is never dropped: if it leaves nothing,
the answer is nothing. ``meta["mentions"]`` (column → values) lets the entity filter find a
chunk that names a product without being about one (a price list, a flyer).

**Extra queries.** ``extra_queries`` (rewrites of the question, say "24" for "two dozen") add
their own keyword and vector lists to the same fusion. The question's own two lists are
always in, so a rewrite can lift a chunk but never push the question's own hits out of the
running alone. Ranks and cosine on a ``Hit`` still describe the question's own lists.

**Any thread.** One connection, opened with ``check_same_thread=False``, and every use of it
(and of the chunk cache) under one lock: an index built on one thread can be searched from
several at once (an investigation fans out). The queries are embedded outside the lock, and
``Retrieval.embed_cost_usd`` is the cost of that one call, not a diff of a shared total.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from array import array
from pathlib import Path
from typing import Any

from agentic_reporting.doc_search import (
    CANDIDATES,
    EVERYONE,
    RRF_K,
    Allowed,
    Hit,
    Retrieval,
    SearchScope,
    all_queries,
    can_read,
    dumps,
    embed_plan,
    embed_queries,
    plan_sync,
    query_words,
    retrieve,
    rrf,
)
from agentic_reporting.documents import Chunk
from agentic_reporting.embeddings import Embedder, cosine

__all__ = ["CANDIDATES", "EVERYONE", "RRF_K", "DocIndex", "Hit", "Retrieval", "SearchScope", "can_read",
           "fts_query", "open_index", "read_rows", "rrf", "vector_of"]

DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chunks (
    id TEXT PRIMARY KEY, source TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL,
    entities TEXT NOT NULL, hash TEXT NOT NULL, vector BLOB NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}');
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(id UNINDEXED, body,
    tokenize = 'porter unicode61');
"""
COLUMNS = "id, source, title, text, entities, hash, vector, meta"


def _blob(v: list[float]) -> bytes:
    return array("f", v).tobytes()


def vector_of(b: bytes) -> list[float]:
    a = array("f")
    a.frombytes(b)
    return a.tolist()


def fts_query(question: str) -> str:
    """Every content word, quoted, OR-ed: recall first, BM25 ranks."""
    return " OR ".join(f'"{w}"' for w in query_words(question))


def open_index(folder: str | Path, name: str, embedder_name: str) -> Any:
    """The document index for the source database ``name``: Postgres when ``DOC_INDEX_URL`` is set
    (ADR-0040), else one SQLite file in ``folder``."""
    from agentic_reporting.embeddings import get_embedder
    embedder = get_embedder(embedder_name)
    url = os.environ.get("DOC_INDEX_URL")
    if url:
        from agentic_reporting.doc_index_pg import PostgresDocIndex
        return PostgresDocIndex(url, name, embedder)
    return DocIndex(Path(folder) / f"docs_{name}_{embedder_name}.sqlite", embedder)


def read_rows(path: str | Path, source: str, embed_model: str) -> list[tuple[Any, ...]]:
    """The rows (``COLUMNS``) of ``source`` in the index file at ``path``. Refuses a file built with
    another embedding model: a question's vector cannot be compared with vectors from another space."""
    file = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    try:
        model = file.execute("SELECT value FROM meta WHERE key = 'embed_model'").fetchone()
        if not model or model[0] != embed_model:
            raise ValueError(f"the index at {path} was built with {model[0] if model else None!r}, "
                             f"this one with {embed_model!r}")
        return file.execute(f"SELECT {COLUMNS} FROM chunks WHERE source = ? ORDER BY id",
                            (source,)).fetchall()
    finally:
        file.close()


class DocIndex:
    def __init__(self, path: str | Path, embedder: Embedder) -> None:
        self.path = Path(path)
        self.embedder = embedder
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.executescript(DDL)
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(chunks)")}
        if "meta" not in cols:               # a file written before stamps: keep every row
            self.conn.execute("ALTER TABLE chunks ADD COLUMN meta TEXT NOT NULL DEFAULT '{}'")
        model = self._meta("embed_model")
        if model is not None and model != embedder.model_id:
            self.conn.executescript("DELETE FROM chunks; DELETE FROM chunks_fts; DELETE FROM meta;")
        self.conn.execute("INSERT OR REPLACE INTO meta VALUES ('embed_model', ?)",
                          (embedder.model_id,))
        self.conn.commit()
        self._cache: list[tuple[Chunk, list[float]]] | None = None

    def _meta(self, key: str) -> str | None:
        with self._lock:
            row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    # --- ingestion -----------------------------------------------------------------------

    def sync(self, chunks: list[Chunk]) -> dict[str, Any]:
        """Make the index hold exactly ``chunks``. Unchanged text is never re-embedded; a
        changed stamp (``entities`` or ``meta``) on unchanged text is rewritten in place."""
        with self._lock:
            return self._sync(chunks)

    def _sync(self, chunks: list[Chunk]) -> dict[str, Any]:
        have = {r[0]: (r[1], r[2], r[3]) for r in
                self.conn.execute("SELECT id, hash, entities, meta FROM chunks").fetchall()}
        plan = plan_sync(chunks, have)
        vecs, stats = embed_plan(plan, self.embedder)
        for c, v in zip(plan.to_embed, vecs, strict=True):
            self._write((c.id, c.source, c.title, c.text, dumps(c.entities), c.hash, _blob(v),
                         dumps(c.meta)), c.body)
        for c in plan.restamped:
            self.conn.execute("UPDATE chunks SET entities = ?, meta = ? WHERE id = ?",
                              (dumps(c.entities), dumps(c.meta), c.id))
        for cid in plan.gone:
            self._delete(cid)
        self.conn.commit()
        self._cache = None
        return stats

    def _write(self, row: tuple[Any, ...], body: str) -> None:
        """One row (``COLUMNS``) and its keyword-search text; replaces the row with the same id."""
        self.conn.execute("DELETE FROM chunks_fts WHERE id = ?", (row[0],))
        self.conn.execute(f"INSERT OR REPLACE INTO chunks ({COLUMNS}) VALUES (?,?,?,?,?,?,?,?)", row)
        self.conn.execute("INSERT INTO chunks_fts VALUES (?, ?)", (row[0], body))

    def _delete(self, cid: str) -> None:
        self.conn.execute("DELETE FROM chunks WHERE id = ?", (cid,))
        self.conn.execute("DELETE FROM chunks_fts WHERE id = ?", (cid,))

    def adopt(self, path: str | Path, source: str) -> dict[str, Any]:
        """Make this index hold, for ``source``, exactly the rows the index file at ``path``
        holds: rows and vectors are copied, nothing is embedded. Other sources are untouched.

        The ingestion pipeline builds the documents' index in S3 (ADR-0038); the chat adopts
        those rows into the index it built from its own image. Both must use one embedding
        model, or a question's vector would be compared with vectors from another space."""
        rows = read_rows(path, source, self.embedder.model_id)
        with self._lock:
            have = dict(self.conn.execute("SELECT id, hash FROM chunks WHERE source = ?",
                                          (source,)).fetchall())
            want = {r[0] for r in rows}
            clash = self.conn.execute(
                f"SELECT id FROM chunks WHERE source != ? AND id IN ({','.join('?' * len(want))})",
                (source, *sorted(want))).fetchall() if want else []
            if clash:
                raise ValueError(f"chunk ids already used by another source: {[r[0] for r in clash][:5]}")
            for r in rows:
                self._write(r, f"{r[2]}. {r[3]}")
            gone = [cid for cid in have if cid not in want]
            for cid in gone:
                self._delete(cid)
            self.conn.commit()
            self._cache = None
        return {"source": source, "rows": len(rows), "deleted": len(gone),
                "added": sum(1 for r in rows if r[0] not in have),
                "changed": sum(1 for r in rows if r[0] in have and have[r[0]] != r[5])}

    def drop_source(self, source: str) -> int:
        """Remove every row of ``source``. Returns how many there were."""
        with self._lock:
            ids = [r[0] for r in self.conn.execute("SELECT id FROM chunks WHERE source = ?", (source,))]
            for cid in ids:
                self._delete(cid)
            self.conn.commit()
            self._cache = None
        return len(ids)

    # --- reading -------------------------------------------------------------------------

    def all(self) -> list[tuple[Chunk, list[float]]]:
        with self._lock:
            if self._cache is None:
                rows = self.conn.execute("SELECT id, source, title, text, entities, vector, meta"
                                         " FROM chunks ORDER BY id")
                self._cache = [(Chunk(r[0], r[1], r[2], r[3], json.loads(r[4]),
                                      json.loads(r[6] or "{}")), vector_of(r[5])) for r in rows]
            return self._cache

    def chunks(self) -> list[Chunk]:
        return [c for c, _ in self.all()]

    def _allowed(self, entities: dict[str, list[str]] | None) -> set[str] | None:
        """Chunks about a wanted value (``entities``) or that name one (``meta["mentions"]``)."""
        if not entities:
            return None
        out = set()
        for c, _ in self.all():
            mentions = c.meta.get("mentions") or {}
            if any(c.entities.get(col) in vals or set(mentions.get(col) or []) & set(vals)
                   for col, vals in entities.items()):
                out.add(c.id)
        return out

    def _visible(self, readers: set[str] | None) -> set[str] | None:
        """The chunks this caller may read; None when that is every chunk (no filter)."""
        rows = self.all()
        ids = {c.id for c, _ in rows if can_read(c, readers)}
        return None if len(ids) == len(rows) else ids

    def allowed(self, scope: SearchScope) -> Allowed:
        """The ids ``scope`` leaves, for ``doc_search.retrieve``; None when no filter applies."""
        limits = [self._visible(scope.readers), scope.only, self._allowed(scope.entities)]
        sets = [set(ids) for ids in limits if ids is not None]
        rows = set.intersection(*sets) if sets else None
        return Allowed(rows, nothing=rows is not None and not rows)

    def keyword(self, question: str, allowed: set[str] | None = None,
                n: int = CANDIDATES) -> list[str]:
        q = fts_query(question)
        if not q:
            return []
        with self._lock:
            rows = self.conn.execute(
                "SELECT id FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts)",
                (q,)).fetchall()
        ids = [r[0] for r in rows if allowed is None or r[0] in allowed]
        return ids[:n]

    def vector(self, qvec: list[float], allowed: set[str] | None = None,
               n: int = CANDIDATES) -> list[tuple[str, float]]:
        scored = [(c.id, cosine(qvec, v)) for c, v in self.all()
                  if allowed is None or c.id in allowed]
        return sorted(scored, key=lambda x: -x[1])[:n]

    def load(self, ids: list[str]) -> dict[str, Chunk]:
        wanted = set(ids)
        return {c.id: c for c in self.chunks() if c.id in wanted}

    def retrieve(self, question: str, k: int = 5, scope: SearchScope | None = None,
                 extra_queries: list[str] | None = None) -> Retrieval:
        """``scope``: which chunks may be searched (``SearchScope``; None = every chunk).
        ``extra_queries``: more lists for the fusion (see the module docstring)."""
        return retrieve(self, lambda queries: embed_queries(self.embedder, queries, self._lock),
                        all_queries(question, extra_queries), k, scope or SearchScope())
