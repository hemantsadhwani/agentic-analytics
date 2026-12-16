"""Retrieval metrics against hand-computed values (the arithmetic is in the comments)."""

from __future__ import annotations

import math

import pytest

from agentic_reporting.retrieval_metrics import (
    full_recall_at_k,
    ndcg_at_k,
    recall_at_k,
    reciprocal_rank,
    summarise,
)

RANKED = ["a", "b", "c", "d", "e"]


def test_recall_at_k_is_a_hit_rate() -> None:
    assert recall_at_k(RANKED, {"c"}, 2) == 0.0          # top 2 = a, b: no c
    assert recall_at_k(RANKED, {"c"}, 3) == 1.0          # top 3 holds c
    assert recall_at_k(RANKED, {"c", "z"}, 3) == 1.0     # ANY relevant id is enough
    assert recall_at_k(RANKED, {"z"}, 10) == 0.0         # k past the end: whole list, no z
    assert recall_at_k([], {"a"}, 5) == 0.0
    assert recall_at_k(RANKED, set(), 5) == 0.0
    assert recall_at_k(RANKED, {"a"}, 0) == 0.0


def test_full_recall_at_k_is_the_share_found() -> None:
    assert full_recall_at_k(RANKED, {"a", "z"}, 3) == 0.5          # 1 of 2
    assert full_recall_at_k(RANKED, {"a", "d", "z"}, 4) == pytest.approx(2 / 3)
    assert full_recall_at_k(RANKED, {"a", "e"}, 99) == 1.0         # k > len: 2 of 2
    assert full_recall_at_k([], {"a"}, 5) == 0.0
    assert full_recall_at_k(RANKED, set(), 5) == 0.0
    assert full_recall_at_k(["a", "a", "b"], {"a", "b"}, 2) == 1.0  # repeats ignored: top 2 = a, b


def test_reciprocal_rank() -> None:
    assert reciprocal_rank(RANKED, {"b"}) == 0.5                   # first hit at place 2
    assert reciprocal_rank(RANKED, {"d", "b"}) == 0.5              # the FIRST relevant counts
    assert reciprocal_rank(RANKED, {"e"}, k=4) == 0.0              # place 5 is past k = 4
    assert reciprocal_rank(RANKED, {"e"}, k=5) == 0.2
    assert reciprocal_rank([], {"a"}) == 0.0
    assert reciprocal_rank(RANKED, set()) == 0.0


def test_ndcg_by_hand() -> None:
    # ranked [b, a], gains a=2, b=1:
    #   DCG   = 1/log2(2) + 2/log2(3) = 1 + 1.26186 = 2.26186
    #   ideal = 2/log2(2) + 1/log2(3) = 2 + 0.63093 = 2.63093
    want = (1 + 2 / math.log2(3)) / (2 + 1 / math.log2(3))
    assert ndcg_at_k(["b", "a"], {"a": 2, "b": 1}) == pytest.approx(want)
    assert round(want, 3) == 0.860
    assert ndcg_at_k(["a", "b"], {"a": 2, "b": 1}) == pytest.approx(1.0)   # the ideal order
    # ranked [x, y, a], gain a=2 only: DCG = 2/log2(4) = 1; ideal = 2/log2(2) = 2; nDCG = 0.5
    assert ndcg_at_k(["x", "y", "a"], {"a": 2}) == pytest.approx(0.5)
    # k = 2 cuts a off: DCG 0
    assert ndcg_at_k(["x", "y", "a"], {"a": 2}, k=2) == 0.0
    # ideal is cut to k too: gains a=2, b=1, k=1, ranked [a] -> 2/2 = 1
    assert ndcg_at_k(["a", "b"], {"a": 2, "b": 1}, k=1) == pytest.approx(1.0)
    # repeats count once: [a, a] with a=2 is the ideal, not more than ideal
    assert ndcg_at_k(["a", "a"], {"a": 2}) == pytest.approx(1.0)
    assert ndcg_at_k([], {"a": 2}) == 0.0
    assert ndcg_at_k(RANKED, {}) == 0.0
    assert ndcg_at_k(RANKED, {"a": 0}) == 0.0


def test_summarise_overall_and_by_slice() -> None:
    rows = [
        # catalogue q1: answer at place 1
        {"ranked": ["a", "b", "c"], "gains": {"a": 2}, "slice": "catalogue"},
        # catalogue q2: answer at place 3, support at place 1
        {"ranked": ["s", "x", "a"], "gains": {"a": 2, "s": 1}, "slice": "catalogue"},
        # promo q3: nothing found in 10
        {"ranked": ["x", "y"], "gains": {"p": 2}, "slice": "promo"},
        # promo q4: must refuse (no relevant chunk) -> not scored, counted
        {"ranked": ["x"], "gains": {}, "slice": "promo"},
        # no slice: answer at place 2
        {"ranked": ["x", "a"], "gains": {"a": 2}},
    ]
    out = summarise(rows, ks=(1, 3))
    assert out["no_relevant"] == 1
    o = out["overall"]
    assert o["n"] == 4 and o["no_relevant"] == 1
    # recall@1: q1 1, q2 1 (s is relevant, gain 1), q3 0, q5 0 -> 2/4
    assert o["recall@1"] == 0.5
    # recall@3: q1 1, q2 1, q3 0, q5 1 -> 3/4
    assert o["recall@3"] == 0.75
    # MRR@10: 1 + 1 + 0 + 1/2 -> 2.5/4 = 0.625
    assert o["mrr@10"] == 0.625
    # nDCG@10:
    #   q1 = 1
    #   q2 = (1/log2(2) + 2/log2(4)) / (2/log2(2) + 1/log2(3)) = 2 / 2.63093 = 0.76019
    #   q3 = 0;  q5 = (2/log2(3)) / 2 = 0.63093
    q2 = 2 / (2 + 1 / math.log2(3))
    want = (1 + q2 + 0 + 1 / math.log2(3)) / 4
    assert o["ndcg@10"] == pytest.approx(round(want, 4))
    cat, promo = out["by_slice"]["catalogue"], out["by_slice"]["promo"]
    assert cat["n"] == 2 and cat["recall@1"] == 1.0 and cat["mrr@10"] == 1.0
    assert cat["ndcg@10"] == pytest.approx(round((1 + q2) / 2, 4))
    assert promo == {"n": 1, "no_relevant": 1, "recall@1": 0.0, "recall@3": 0.0,
                     "mrr@10": 0.0, "ndcg@10": 0.0}
    assert set(out["by_slice"]) == {"catalogue", "promo"}


def test_summarise_with_nothing_to_score() -> None:
    out = summarise([{"ranked": ["a"], "gains": {}}])
    assert out["no_relevant"] == 1 and out["overall"]["n"] == 0
    assert out["overall"]["recall@5"] is None and out["overall"]["ndcg@10"] is None
    assert summarise([])["overall"]["n"] == 0
