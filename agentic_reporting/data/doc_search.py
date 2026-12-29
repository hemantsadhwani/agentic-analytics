"""One document search: the result types, who may read a chunk, and the order of the steps.

    found = retrieve(index, embed, queries, k=5, scope=SearchScope(readers={"finance"}))

``doc_index.DocIndex`` brings the two searches (words and meaning); what happens around them is here.

* **Hybrid.** Keyword search finds exact names and codes ("Mountain-200"); vector search finds meaning
  ("lightest frame" ~ "best quality aluminum frame"). Each gives a ranked list of 20. Reciprocal rank
  fusion scores a chunk ``sum(1 / (60 + rank))`` over the lists it is in: no model, no tuning.
* **Readers are closed by default and never dropped.** A chunk stamped for a group is searched only
  for a caller in that group. The filter runs before ranking, so a hidden chunk never takes a rank.
* **``only`` is strict.** Nothing left to search: no hits.
* **An entity filter is a hint.** A named product model or subcategory narrows the search ("the
  Mountain-200's battery life" must not be answered from the Taillight's batteries). When no chunk
  matches it, it is dropped and the result says so. A category word (Bikes) never filters: measured on
  the golden set, it lost the Hitch Rack for "How many bikes does the Hitch Rack carry?".
* **Extra queries** (rewrites of the question) add their own two lists to the same fusion. Ranks and
  cosine on a ``Hit`` still describe the question's own lists.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from threading import RLock
from typing import Any, Protocol

from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.embeddings import Embedder
from agentic_reporting.data.schema_graph import STOP, TIME_WORDS

RRF_K = 60
CANDIDATES = 20
EVERYONE = "all"                      # meta["readers"] value: open to every caller
NOBODY = "-"                          # stored for a chunk whose list of readers is empty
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
    # Set by ``eval/retrieval.py`` only; an index alone leaves the defaults.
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
class Found:
    """One chunk in one ranked list, best first. ``cosine`` is 0 in a keyword list."""
    chunk: Chunk
    cosine: float = 0.0


class SearchLists(Protocol):
    """What an index brings to ``retrieve``: two ranked lists per query, keyword then vector."""

    def search(self, queries: list[str], vectors: list[list[float]],
               scope: SearchScope) -> list[list[Found]]: ...


EmbedQueries = Callable[[list[str]], tuple[list[list[float]], float]]


def retrieve(index: SearchLists, embed: EmbedQueries, queries: list[str], k: int,
             scope: SearchScope) -> Retrieval:
    """The top ``k`` chunks for ``queries`` (``all_queries``: the question first). ``embed``
    returns the queries' vectors and what that one call cost."""
    if scope.only is not None and not scope.only:
        return Retrieval([], 0, 0.0, queries=queries)
    vectors, cost = embed(queries)
    lists = index.search(queries, vectors, scope)
    dropped = False
    if scope.entities and scope.only is None and not any(lists):
        dropped = True                    # no chunk is about that product: search without the hint
        lists = index.search(queries, vectors, replace(scope, entities=None))
    found_any = any(lists)
    cosines = [found.cosine for found in lists[1]]
    return Retrieval(_top_hits(lists, k), len(lists[0]), round(max(cosines, default=0.0), 4),
                     filtered_by=dict(scope.entities or {}) if found_any and not dropped else {},
                     filter_dropped=dropped, embed_cost_usd=cost, queries=queries)


def _top_hits(lists: list[list[Found]], k: int) -> list[Hit]:
    """The fused top ``k``. Ranks and cosine describe the question's own two lists (the first two)."""
    ids = [[found.chunk.id for found in ranked] for ranked in lists]
    chunks = {found.chunk.id: found.chunk for ranked in lists for found in ranked}
    cosines = {found.chunk.id: found.cosine for found in lists[1]}
    fused = rrf(*ids)
    top = sorted(fused, key=lambda chunk_id: (-fused[chunk_id], chunk_id))[:k]
    return [Hit(chunks[chunk_id], round(fused[chunk_id], 6), _rank(ids[0], chunk_id),
                _rank(ids[1], chunk_id), round(cosines.get(chunk_id, 0.0), 4)) for chunk_id in top]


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


def readers_of(chunk: Chunk) -> list[str]:
    """The groups that may read ``chunk``, as the index stores them. Never empty: a chunk open to all
    says ``"all"``, and one that nobody may read says ``NOBODY``."""
    stamp = chunk.meta.get("readers") if chunk.meta else None
    if stamp is None:
        return [EVERYONE]
    groups = {stamp} if isinstance(stamp, str) else set(stamp)
    return sorted(groups) or [NOBODY]


# --- what a sync has to do --------------------------------------------------------------------

@dataclass(frozen=True)
class SyncPlan:
    """The difference between the chunks wanted and the rows an index holds."""
    to_embed: list[Chunk]             # new chunks and changed texts, in the caller's order
    added: int                        # how many of them are new
    restamped: list[Chunk]            # only ``entities`` or ``meta`` changed: no new embedding
    unchanged: int
    gone: list[str]                   # ids no longer wanted


def stamp_of(chunk: Chunk) -> str:
    """What a chunk is about and who may read it, as stable JSON: equal stamps compare equal."""
    return json.dumps({"entities": chunk.entities, "meta": chunk.meta}, sort_keys=True)


def plan_sync(chunks: list[Chunk], have: dict[str, tuple[str, str]]) -> SyncPlan:
    """``have``: chunk id -> (text hash, stamp)."""
    to_embed, restamped = [], []
    for chunk in chunks:
        stored_hash, stamp = have.get(chunk.id, ("", ""))
        if stored_hash != chunk.hash:
            to_embed.append(chunk)
        elif stamp != stamp_of(chunk):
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
