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
Python. At a few thousand chunks that takes milliseconds and needs no extra dependency; the
enterprise version is Postgres with pgvector and an HNSW index (``docs/guide/13``).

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
import re
import sqlite3
import threading
from array import array
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentic_reporting.documents import Chunk
from agentic_reporting.embeddings import Embedder, cosine
from agentic_reporting.schema_graph import STOP, TIME_WORDS

RRF_K = 60
CANDIDATES = 20
_WORD_RE = re.compile(r"[A-Za-z0-9]+")

DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chunks (
    id TEXT PRIMARY KEY, source TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL,
    entities TEXT NOT NULL, hash TEXT NOT NULL, vector BLOB NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}');
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(id UNINDEXED, body,
    tokenize = 'porter unicode61');
"""
EVERYONE = "all"                      # meta["readers"] value: open to every caller


@dataclass
class Hit:
    chunk: Chunk
    score: float                      # reciprocal rank fusion score
    keyword_rank: int | None          # 1-based, None if keyword search missed it
    vector_rank: int | None
    cosine: float


@dataclass
class Retrieval:
    hits: list[Hit]
    keyword_hits: int                 # how many chunks keyword search found at all
    max_cosine: float
    filtered_by: dict[str, list[str]] = field(default_factory=dict)
    filter_dropped: bool = False
    embed_cost_usd: float = 0.0       # every query embedding of this call, and only those
    queries: list[str] = field(default_factory=list)    # the question first, then extra queries
    # Set by ``retrieval.Retriever`` only; an index alone leaves the defaults.
    rewrites: list[str] = field(default_factory=list)   # what the query rewriter added
    reranked: bool = False
    rerank_ok: bool | None = None     # None: no reranker ran; False: it failed open
    extra_cost_usd: float = 0.0       # rewriter + reranker model cost
    extra_latency_ms: int = 0         # rewriter + reranker wall time
    step_notes: list[str] = field(default_factory=list)  # why a step failed open, if one did


@dataclass(frozen=True)
class SearchScope:
    """Which chunks a search may return. ``entities``: only chunks about these values
    (column -> values); dropped when no chunk is about them. ``only``: these chunk ids and no
    others, strictly (an investigation searches the promotions and data notes code found
    eligible). ``readers``: the caller's groups; chunks stamped for other groups are never
    searched."""
    entities: dict[str, list[str]] | None = None
    only: set[str] | None = None
    readers: set[str] | None = None


def _dumps(value: dict[str, Any]) -> str:
    """Stable JSON, so a stored stamp compares equal to the same stamp written again."""
    return json.dumps(value, sort_keys=True)


def _same_json(stored: str | None, value: dict[str, Any]) -> bool:
    """Stored JSON text and a stamp, compared in one stable form (an index written before
    ``sort_keys`` keeps its key order on disk; that is not a change)."""
    try:
        return _dumps(json.loads(stored or "{}")) == _dumps(value)
    except (TypeError, ValueError):
        return False


def can_read(chunk: Chunk, readers: set[str] | None) -> bool:
    """Open chunk (no ``readers`` stamp), ``"all"``, or a shared group. No groups: open only."""
    stamp = chunk.meta.get("readers") if chunk.meta else None
    if stamp is None:
        return True
    allowed = {stamp} if isinstance(stamp, str) else set(stamp)
    return EVERYONE in allowed or bool(readers and allowed & set(readers))


def _blob(v: list[float]) -> bytes:
    return array("f", v).tobytes()


def _vec(b: bytes) -> list[float]:
    a = array("f")
    a.frombytes(b)
    return a.tolist()


def fts_query(question: str) -> str:
    """Every content word, quoted, OR-ed: recall first, BM25 ranks."""
    words = [w.lower() for w in _WORD_RE.findall(question)]
    words = [w for w in dict.fromkeys(words) if w not in STOP and w not in TIME_WORDS]
    return " OR ".join(f'"{w}"' for w in words)


def rrf(*ranked: list[str], k: int = RRF_K) -> dict[str, float]:
    scores: dict[str, float] = {}
    for lst in ranked:
        for rank, cid in enumerate(lst, 1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    return scores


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
        want = {c.id: c for c in chunks}
        todo = [c for c in chunks if c.id not in have or have[c.id][0] != c.hash]
        restamp = [c for c in chunks if c.id in have and have[c.id][0] == c.hash
                   and not (_same_json(have[c.id][1], c.entities)
                            and _same_json(have[c.id][2], c.meta))]
        gone = [cid for cid in have if cid not in want]
        t0, c0 = self.embedder.tokens, self.embedder.cost_usd
        vecs = self.embedder.embed([c.body for c in todo], kind="document") if todo else []
        for c, v in zip(todo, vecs, strict=True):
            self.conn.execute("DELETE FROM chunks_fts WHERE id = ?", (c.id,))
            self.conn.execute(
                "INSERT OR REPLACE INTO chunks (id, source, title, text, entities, hash, vector, meta)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (c.id, c.source, c.title, c.text, _dumps(c.entities), c.hash, _blob(v),
                 _dumps(c.meta)))
            self.conn.execute("INSERT INTO chunks_fts VALUES (?, ?)", (c.id, c.body))
        for c in restamp:
            self.conn.execute("UPDATE chunks SET entities = ?, meta = ? WHERE id = ?",
                              (_dumps(c.entities), _dumps(c.meta), c.id))
        for cid in gone:
            self.conn.execute("DELETE FROM chunks WHERE id = ?", (cid,))
            self.conn.execute("DELETE FROM chunks_fts WHERE id = ?", (cid,))
        self.conn.commit()
        self._cache = None
        return {"added": sum(1 for c in todo if c.id not in have),
                "updated": sum(1 for c in todo if c.id in have),
                "deleted": len(gone), "restamped": len(restamp),
                "unchanged": len(chunks) - len(todo) - len(restamp),
                "embed_tokens": self.embedder.tokens - t0,
                "embed_cost_usd": round(self.embedder.cost_usd - c0, 8),
                "embed_model": self.embedder.model_id}

    def adopt(self, path: str | Path, source: str) -> dict[str, Any]:
        """Make this index hold, for ``source``, exactly the rows the index file at ``path``
        holds: rows and vectors are copied, nothing is embedded. Other sources are untouched.

        The ingestion pipeline builds the documents' index in S3 (ADR-0038); the chat adopts
        those rows into the index it built from its own image. Both must use one embedding
        model, or a question's vector would be compared with vectors from another space."""
        other = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
        try:
            model = other.execute("SELECT value FROM meta WHERE key = 'embed_model'").fetchone()
            if not model or model[0] != self.embedder.model_id:
                raise ValueError(f"the index at {path} was built with {model[0] if model else None!r}, "
                                 f"this one with {self.embedder.model_id!r}")
            rows = other.execute(
                "SELECT id, source, title, text, entities, hash, vector, meta FROM chunks"
                " WHERE source = ? ORDER BY id", (source,)).fetchall()
        finally:
            other.close()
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
                self.conn.execute("DELETE FROM chunks_fts WHERE id = ?", (r[0],))
                self.conn.execute(
                    "INSERT OR REPLACE INTO chunks (id, source, title, text, entities, hash, vector, meta)"
                    " VALUES (?,?,?,?,?,?,?,?)", r)
                self.conn.execute("INSERT INTO chunks_fts VALUES (?, ?)", (r[0], f"{r[2]}. {r[3]}"))
            gone = [cid for cid in have if cid not in want]
            for cid in gone:
                self.conn.execute("DELETE FROM chunks WHERE id = ?", (cid,))
                self.conn.execute("DELETE FROM chunks_fts WHERE id = ?", (cid,))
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
                self.conn.execute("DELETE FROM chunks WHERE id = ?", (cid,))
                self.conn.execute("DELETE FROM chunks_fts WHERE id = ?", (cid,))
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
                                      json.loads(r[6] or "{}")), _vec(r[5])) for r in rows]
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

    def retrieve(self, question: str, k: int = 5, scope: SearchScope | None = None,
                 extra_queries: list[str] | None = None) -> Retrieval:
        """``scope``: which chunks may be searched (``SearchScope``; None = every chunk).
        ``extra_queries``: more lists for the fusion (see the module docstring)."""
        scope = scope or SearchScope()
        entities, only = scope.entities, scope.only
        queries = [question] + [q for q in dict.fromkeys(
            (x or "").strip() for x in (extra_queries or []))
            if q and q.lower() != question.strip().lower()]
        visible = self._visible(scope.readers)
        searchable: set[str] | None = None if only is None else set(only)
        if visible is not None:
            searchable = visible if searchable is None else searchable & visible
        if searchable is not None and not searchable:
            return Retrieval([], 0, 0.0, queries=queries)
        allowed = self._allowed(entities)
        dropped = False
        if allowed is None:
            allowed = searchable
        else:
            allowed = allowed if searchable is None else allowed & searchable
            if not allowed:
                if only is not None:          # ``only`` is strict, as before: nothing to search
                    return Retrieval([], 0, 0.0, queries=queries)
                allowed, dropped = searchable, True
        qvecs, cost = self._embed_queries(queries)
        kw = self.keyword(question, allowed)
        vec = self.vector(qvecs[0], allowed)
        lists: list[list[str]] = [kw, [cid for cid, _ in vec]]
        for q, qv in zip(queries[1:], qvecs[1:], strict=True):
            lists += [self.keyword(q, allowed), [cid for cid, _ in self.vector(qv, allowed)]]
        cos = dict(vec)
        fused = rrf(*lists)
        by_id = {c.id: c for c in self.chunks()}
        order = sorted(fused, key=lambda cid: (-fused[cid], cid))[:k]
        hits = [Hit(by_id[cid], round(fused[cid], 6),
                    kw.index(cid) + 1 if cid in kw else None,
                    next((i for i, (x, _) in enumerate(vec, 1) if x == cid), None),
                    round(cos.get(cid, 0.0), 4)) for cid in order]
        return Retrieval(hits, len(kw), round(max(cos.values(), default=0.0), 4),
                         filtered_by={} if dropped else dict(entities or {}),
                         filter_dropped=dropped, embed_cost_usd=cost, queries=queries)

    def _embed_query(self, question: str) -> tuple[list[float], float]:
        vecs, cost = self._embed_queries([question])
        return vecs[0], cost

    def _embed_queries(self, queries: list[str]) -> tuple[list[list[float]], float]:
        """The queries' vectors (one embedder call) and the cost of that call. An embedder
        without ``embed_with_cost`` is diffed under the lock, so overlapping calls cannot mix."""
        with_cost = getattr(self.embedder, "embed_with_cost", None)
        if with_cost is not None:
            vecs, cost = with_cost(list(queries), kind="query")
            return vecs, cost
        with self._lock:
            c0 = self.embedder.cost_usd
            vecs = self.embedder.embed(list(queries), kind="query")
            return vecs, self.embedder.cost_usd - c0
