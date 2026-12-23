"""What every document index shares: the result types, who may read a chunk, and the search flow.

    found = retrieve(rows, embed, queries, k=5, scope=SearchScope(readers={"finance"}))

Two indexes use it: ``doc_index.DocIndex`` (one SQLite file) and ``doc_index_pg.PostgresDocIndex``
(Postgres with pgvector, ADR-0040). Each brings its own keyword search, vector search and filters
(``SearchRows``); the order of the steps, the rank fusion and the rules below are written once, here.

* **Readers are closed by default and never dropped.** A chunk stamped for a group is searched only
  for a caller in that group. The filter runs before ranking, so a hidden chunk never takes a rank.
* **``only`` is strict.** Nothing left to search: no hits, and no embedding is paid for.
* **An entity filter is a hint.** When no chunk matches it, it is dropped and the result says so.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import RLock
from typing import Any, Protocol

from agentic_reporting.documents import Chunk
from agentic_reporting.embeddings import Embedder
from agentic_reporting.schema_graph import STOP, TIME_WORDS

RRF_K = 60
CANDIDATES = 20
EVERYONE = "all"                      # meta["readers"] value: open to every caller
_WORD_RE = re.compile(r"[A-Za-z0-9]+")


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


# --- one search ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Allowed:
    """The rows one search may rank. ``rows`` is the store's own form of them (a set of ids, or a
    condition in SQL). ``nothing``: a filter was given and it left no row."""
    rows: Any
    nothing: bool = False


class SearchRows(Protocol):
    """What a store brings to ``retrieve``: its filter, its two searches and its rows."""

    def allowed(self, scope: SearchScope) -> Allowed: ...
    def keyword(self, question: str, rows: Any) -> list[str]: ...
    def vector(self, vector: list[float], rows: Any) -> list[tuple[str, float]]: ...
    def load(self, ids: list[str]) -> dict[str, Chunk]: ...


EmbedQueries = Callable[[list[str]], tuple[list[list[float]], float]]


def retrieve(store: SearchRows, embed: EmbedQueries, queries: list[str], k: int,
             scope: SearchScope) -> Retrieval:
    """The top ``k`` chunks for ``queries`` (``all_queries``: the question first). ``embed``
    returns the queries' vectors and what that one call cost."""
    chosen = store.allowed(SearchScope(only=scope.only, readers=scope.readers))
    if chosen.nothing:
        return Retrieval([], 0, 0.0, queries=queries)
    dropped = False
    if scope.entities:
        narrowed = store.allowed(scope)
        if narrowed.nothing and scope.only is not None:    # ``only`` is strict: nothing to search
            return Retrieval([], 0, 0.0, queries=queries)
        dropped = narrowed.nothing
        chosen = chosen if dropped else narrowed
    vectors, cost = embed(queries)
    keyword = store.keyword(queries[0], chosen.rows)
    nearest = store.vector(vectors[0], chosen.rows)
    ranked = [keyword, [chunk_id for chunk_id, _ in nearest]]
    for query, vector in zip(queries[1:], vectors[1:], strict=True):
        ranked.append(store.keyword(query, chosen.rows))
        ranked.append([chunk_id for chunk_id, _ in store.vector(vector, chosen.rows)])
    cosines = dict(nearest)
    return Retrieval(_top_hits(store, ranked, cosines, k), len(keyword),
                     round(max(cosines.values(), default=0.0), 4),
                     filtered_by={} if dropped else dict(scope.entities or {}),
                     filter_dropped=dropped, embed_cost_usd=cost, queries=queries)


def _top_hits(store: SearchRows, ranked: list[list[str]], cosines: dict[str, float],
              k: int) -> list[Hit]:
    """The fused top ``k``. Ranks and cosine describe the question's own two lists (the first two)."""
    fused = rrf(*ranked)
    top = sorted(fused, key=lambda chunk_id: (-fused[chunk_id], chunk_id))[:k]
    chunks = store.load(top)
    return [Hit(chunks[chunk_id], round(fused[chunk_id], 6), _rank(ranked[0], chunk_id),
                _rank(ranked[1], chunk_id), round(cosines.get(chunk_id, 0.0), 4)) for chunk_id in top]


def _rank(ranked: list[str], chunk_id: str) -> int | None:
    return ranked.index(chunk_id) + 1 if chunk_id in ranked else None


def rrf(*ranked: list[str], k: int = RRF_K) -> dict[str, float]:
    scores: dict[str, float] = {}
    for lst in ranked:
        for rank, cid in enumerate(lst, 1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    return scores


# --- the question ---------------------------------------------------------------------------

def query_words(question: str) -> list[str]:
    """The question's content words, lower case, each once: what keyword search looks for."""
    words = [w.lower() for w in _WORD_RE.findall(question)]
    return [w for w in dict.fromkeys(words) if w not in STOP and w not in TIME_WORDS]


def all_queries(question: str, extra_queries: list[str] | None) -> list[str]:
    """The question, then each different extra query that is not empty and not the question."""
    extra = dict.fromkeys((query or "").strip() for query in extra_queries or [])
    return [question] + [q for q in extra if q and q.lower() != question.strip().lower()]


def embed_queries(embedder: Embedder, queries: list[str],
                  lock: RLock) -> tuple[list[list[float]], float]:
    """The queries' vectors (one embedder call) and the cost of that call. An embedder
    without ``embed_with_cost`` is diffed under the lock, so overlapping calls cannot mix."""
    with_cost = getattr(embedder, "embed_with_cost", None)
    if with_cost is not None:
        vecs, cost = with_cost(list(queries), kind="query")
        return vecs, cost
    with lock:
        before = embedder.cost_usd
        vecs = embedder.embed(list(queries), kind="query")
        return vecs, embedder.cost_usd - before


# --- the stamps -------------------------------------------------------------------------------

def can_read(chunk: Chunk, readers: set[str] | None) -> bool:
    """Open chunk (no ``readers`` stamp), ``"all"``, or a shared group. No groups: open only."""
    stamp = chunk.meta.get("readers") if chunk.meta else None
    if stamp is None:
        return True
    allowed = {stamp} if isinstance(stamp, str) else set(stamp)
    return EVERYONE in allowed or bool(readers and allowed & set(readers))


def dumps(value: dict[str, Any]) -> str:
    """Stable JSON, so a stored stamp compares equal to the same stamp written again."""
    return json.dumps(value, sort_keys=True)


def same_json(stored: str | None, value: dict[str, Any]) -> bool:
    """Stored JSON text and a stamp, compared in one stable form (an index written before
    ``sort_keys`` keeps its key order on disk; that is not a change)."""
    try:
        return dumps(json.loads(stored or "{}")) == dumps(value)
    except (TypeError, ValueError):
        return False


# --- what a sync has to do --------------------------------------------------------------------

@dataclass(frozen=True)
class SyncPlan:
    """The difference between the chunks wanted and the rows a store holds."""
    to_embed: list[Chunk]             # new chunks and changed texts, in the caller's order
    added: int                        # how many of them are new
    restamped: list[Chunk]            # only ``entities`` or ``meta`` changed: rewrite in place
    unchanged: int
    gone: list[str]                   # ids no longer wanted


def plan_sync(chunks: list[Chunk], have: dict[str, tuple[str, str, str]]) -> SyncPlan:
    """``have``: chunk id -> (hash, entities as JSON text, meta as JSON text)."""
    to_embed, restamped = [], []
    for chunk in chunks:
        stored = have.get(chunk.id)
        if stored is None or stored[0] != chunk.hash:
            to_embed.append(chunk)
        elif not (same_json(stored[1], chunk.entities) and same_json(stored[2], chunk.meta)):
            restamped.append(chunk)
    wanted = {chunk.id for chunk in chunks}
    return SyncPlan(to_embed, sum(1 for chunk in to_embed if chunk.id not in have), restamped,
                    len(chunks) - len(to_embed) - len(restamped),
                    [chunk_id for chunk_id in have if chunk_id not in wanted])


def embed_plan(plan: SyncPlan, embedder: Embedder) -> tuple[list[list[float]], dict[str, Any]]:
    """The vectors of ``plan.to_embed``, and the numbers ``sync`` returns."""
    tokens, cost = embedder.tokens, embedder.cost_usd
    texts = [chunk.body for chunk in plan.to_embed]
    vectors = embedder.embed(texts, kind="document") if texts else []
    return vectors, {"added": plan.added, "updated": len(plan.to_embed) - plan.added,
                     "deleted": len(plan.gone), "restamped": len(plan.restamped), "unchanged": plan.unchanged,
                     "embed_tokens": embedder.tokens - tokens,
                     "embed_cost_usd": round(embedder.cost_usd - cost, 8),
                     "embed_model": embedder.model_id}
