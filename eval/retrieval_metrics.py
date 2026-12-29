"""Retrieval metrics: did the right chunks come back, and how high? Pure functions, no I/O.

``ranked`` is the list of chunk ids a search returned, best first. Repeats are ignored (only
the first place of an id counts). Every metric looks at the top ``k`` only.

**recall@k (hit rate).** 1.0 if ANY relevant id is in the top k, else 0.0. With one or two
answer chunks per question this is the "recall@k" people usually quote. Example: ranked
[a, b, c], relevant {c}: recall@2 = 0.0, recall@3 = 1.0.

**full recall@k.** The share of the relevant ids found in the top k. Example: ranked [a, b, c],
relevant {a, d}: full recall@3 = 1/2 = 0.5.

**Reciprocal rank (MRR when averaged).** 1 / the place of the first relevant id within k, else
0.0. Example: ranked [a, b, c], relevant {b}: 1/2 = 0.5.

**nDCG@k.** Graded: each id has a gain (2 = the answer chunk, 1 = a supporting chunk). A gain at
place r counts ``gain / log2(r + 1)``: place 1 counts in full, place 3 counts half. The sum
(DCG) is divided by the best possible sum (the gains sorted high to low), so 1.0 is a perfect
order. Example: ranked [b, a], gains {a: 2, b: 1}: DCG = 1/log2(2) + 2/log2(3) = 1 + 1.262 =
2.262; ideal = 2/1 + 1/1.585 = 2.631; nDCG = 0.860.

**summarise.** Means over many questions, overall and per slice. A question with no relevant
chunk (one the bot must refuse) has nothing to find: it is left out of these means and counted
as ``no_relevant``; refusals are measured on answers, not on retrieval.
"""

from __future__ import annotations

import math
from typing import Any

MRR_K = 10
NDCG_K = 10


def _top(ranked: list[str], k: int) -> list[str]:
    """The first ``k`` distinct ids, in order."""
    return list(dict.fromkeys(ranked))[:max(k, 0)]


def recall_at_k(ranked: list[str], relevant: set[str], k: int) -> float:
    """Hit rate: 1.0 if any relevant id is in the top ``k``, else 0.0."""
    return 1.0 if set(_top(ranked, k)) & set(relevant) else 0.0


def full_recall_at_k(ranked: list[str], relevant: set[str], k: int) -> float:
    """Share of the relevant ids in the top ``k``; 0.0 when nothing is relevant."""
    if not relevant:
        return 0.0
    return len(set(_top(ranked, k)) & set(relevant)) / len(relevant)


def reciprocal_rank(ranked: list[str], relevant: set[str], k: int = MRR_K) -> float:
    """1 / place of the first relevant id within ``k``, else 0.0."""
    for place, cid in enumerate(_top(ranked, k), 1):
        if cid in relevant:
            return 1.0 / place
    return 0.0


def ndcg_at_k(ranked: list[str], gains: dict[str, float], k: int = NDCG_K) -> float:
    """DCG of ``ranked`` over the DCG of the ideal order of ``gains``; 0.0 if no gain."""
    ideal = sorted((g for g in gains.values() if g > 0), reverse=True)[:max(k, 0)]
    idcg = sum(g / math.log2(place + 1) for place, g in enumerate(ideal, 1))
    if idcg <= 0:
        return 0.0
    dcg = sum(gains.get(cid, 0.0) / math.log2(place + 1)
              for place, cid in enumerate(_top(ranked, k), 1) if gains.get(cid, 0.0) > 0)
    return dcg / idcg


def _block(rows: list[dict[str, Any]], ks: tuple[int, ...], no_relevant: int) -> dict[str, Any]:
    n = len(rows)
    out: dict[str, Any] = {"n": n, "no_relevant": no_relevant}

    def mean(values: list[float]) -> float | None:
        return round(sum(values) / n, 4) if n else None

    for k in ks:
        out[f"recall@{k}"] = mean([recall_at_k(r["ranked"], _relevant(r), k) for r in rows])
    out[f"mrr@{MRR_K}"] = mean([reciprocal_rank(r["ranked"], _relevant(r), MRR_K) for r in rows])
    out[f"ndcg@{NDCG_K}"] = mean([ndcg_at_k(r["ranked"], r["gains"], NDCG_K) for r in rows])
    return out


def _relevant(row: dict[str, Any]) -> set[str]:
    return {cid for cid, g in (row.get("gains") or {}).items() if g > 0}


def summarise(rows: list[dict[str, Any]], ks: tuple[int, ...] = (1, 3, 5, 10)) -> dict[str, Any]:
    """Rows: ``{"ranked": [...], "gains": {id: gain}, "slice": "<name>"}`` (slice optional).

    Returns ``{"overall": block, "by_slice": {name: block}, "no_relevant": n}``; a block holds
    ``n`` (questions scored), ``no_relevant``, ``recall@k`` for each k, ``mrr@10`` and
    ``ndcg@10``. A mean over no questions is None, not 0. Rows without a slice count in
    ``overall`` only."""
    scored = [r for r in rows if _relevant(r)]
    empty = [r for r in rows if not _relevant(r)]
    names = sorted({r["slice"] for r in rows if r.get("slice") is not None}, key=str)
    by_slice = {name: _block([r for r in scored if r.get("slice") == name], ks,
                             sum(1 for r in empty if r.get("slice") == name)) for name in names}
    return {"overall": _block(scored, ks, len(empty)), "by_slice": by_slice,
            "no_relevant": len(empty)}
