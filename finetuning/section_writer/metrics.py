"""How close is a draft to the text the reviewer approved? Plain Python, no library.

* ``word_distance(a, b)``: the edit distance in WORDS (insert, delete or replace one word),
  divided by the longer text's word count. 0.0 = the same words; 1.0 = nothing in common.
  Words, not letters: a reviewer edits words, and it is 25 times fewer steps on a section.
* "would be approved unchanged": a distance of at most ``config.UNCHANGED_MAX_DISTANCE``.

This is the offline stand-in for the real measure, "edits per section at the gate".
"""

from __future__ import annotations

import statistics
from typing import Any

from finetuning.section_writer import config


def words(text: str | None) -> list[str]:
    return (text or "").split()


def levenshtein(a: list[str], b: list[str]) -> int:
    """The fewest single-word inserts, deletes and replacements that turn ``a`` into ``b``.

    The classic table, one row at a time (memory is one row, not the whole table)."""
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, wa in enumerate(a, 1):
        cur = [i]
        for j, wb in enumerate(b, 1):
            cur.append(min(prev[j] + 1,                 # delete wa
                           cur[j - 1] + 1,              # insert wb
                           prev[j - 1] + (wa != wb)))   # keep or replace
        prev = cur
    return prev[-1]


def word_distance(a: str | None, b: str | None) -> float:
    """Normalised word edit distance, 0.0 to 1.0. Two empty texts are 0.0 apart."""
    wa, wb = words(a), words(b)
    longest = max(len(wa), len(wb))
    return levenshtein(wa, wb) / longest if longest else 0.0


def unchanged(distance: float | None) -> bool:
    return distance is not None and distance <= config.UNCHANGED_MAX_DISTANCE


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """One arm's numbers from its per-section rows (see ``evaluate.score_section``).

    A section the model could not draft counts as distance 1.0 (the reviewer rewrites it),
    as not first-pass, and its cost still counts."""
    n = len(rows)
    dists = [1.0 if r["distance"] is None else r["distance"] for r in rows]
    passed = sum(1 for r in rows if r["first_pass"])
    usd = sum(r["usd"] for r in rows)
    return {
        "sections": n,
        "draft_failures": sum(1 for r in rows if r["failure"]),
        "mean_distance": round(statistics.fmean(dists), 4) if n else None,
        "median_distance": round(statistics.median(dists), 4) if n else None,
        "unchanged_share": round(sum(1 for d in dists if unchanged(d)) / n, 4) if n else None,
        "first_pass_rate": round(passed / n, 4) if n else None,
        "unverified_numbers": sum(r["unverified"] for r in rows),
        "usd": round(usd, 6),
        "usd_per_section": round(usd / n, 6) if n else None,
        "usd_per_passing_section": round(usd / passed, 6) if passed else None,
        "seconds_per_section": round(sum(r["seconds"] for r in rows) / n, 3) if n else None,
    }
