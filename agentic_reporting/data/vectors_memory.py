"""``MemoryVectors``: the calls ``doc_index`` makes to Amazon S3 Vectors, answered in this process.

For tests, the offline evals and the fake provider. It is a stand-in, not a store: nothing is saved,
and every search compares every row. It refuses what the real service refuses (an empty list in the
metadata, a zero query vector), so a test cannot pass on something AWS would reject.
``tests/data/test_doc_index_contract.py`` runs the same tests on this and on the real service.
"""

from __future__ import annotations

import math
import re
import threading
from collections import Counter
from typing import Any

from agentic_reporting.data.schema_graph import STOP, stem

PAGE = 1000
K1, B = 1.2, 0.75                     # BM25's usual settings


class Refused(ValueError):
    """The real service answers ``ValidationException`` here."""


def _terms(text: str) -> list[str]:
    words = re.findall(r"[^\W_]+", text.lower())
    return [stem(word) for word in words if word not in STOP]


def _matches(condition: dict[str, Any], metadata: dict[str, Any]) -> bool:
    """The parts of the service's filter language that ``doc_index`` uses: ``$and`` and ``$in``.
    A list in the metadata matches when any of its values does; a missing key never matches."""
    if "$and" in condition:
        return all(_matches(part, metadata) for part in condition["$and"])
    (key, wanted), = condition.items()
    if key not in metadata:
        return False
    held = metadata[key]
    return bool(set(held if isinstance(held, list) else [held]) & set(wanted["$in"]))


class MemoryVectors:
    def __init__(self) -> None:
        self._rows: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def put_vectors(self, *, vectors: list[dict[str, Any]], **_: Any) -> dict[str, Any]:
        for row in vectors:
            empty = [key for key, value in row["metadata"].items() if value == []]
            if empty:
                raise Refused(f"{row['key']}: empty arrays are not allowed in metadata: {empty}")
        with self._lock:
            self._rows |= {row["key"]: row for row in vectors}
        return {}

    def delete_vectors(self, *, keys: list[str], **_: Any) -> dict[str, Any]:
        with self._lock:
            for key in keys:
                self._rows.pop(key, None)
        return {}

    def get_vectors(self, *, keys: list[str], **_: Any) -> dict[str, Any]:
        with self._lock:
            return {"vectors": [self._rows[key] for key in keys if key in self._rows]}

    def list_vectors(self, *, nextToken: str = "0", **_: Any) -> dict[str, Any]:  # noqa: N803  AWS's own name
        start = int(nextToken)
        with self._lock:
            rows = list(self._rows.values())
        more = {"nextToken": str(start + PAGE)} if len(rows) > start + PAGE else {}
        return {"vectors": rows[start:start + PAGE], **more}

    def query_vectors(self, *, topK: int, filter: dict[str, Any], **search: Any) -> dict[str, Any]:  # noqa: N803  AWS's own names
        with self._lock:
            rows = [row for row in self._rows.values() if _matches(filter, row["metadata"])]
            everything = list(self._rows.values())
        if "queryTexts" in search:
            ranked = _by_words(rows, everything, search["queryTexts"][0])
        else:
            ranked = _by_distance(rows, search["queryVector"]["float32"])
        return {"vectors": ranked[:topK]}


def _by_distance(rows: list[dict[str, Any]], vector: list[float]) -> list[dict[str, Any]]:
    if not any(vector):
        raise Refused("the query vector has no direction")
    length = math.hypot(*vector)
    ranked = []
    for row in rows:
        held = row["data"]["float32"]
        product = sum(a * b for a, b in zip(vector, held, strict=True))
        cosine = product / (length * (math.hypot(*held) or 1.0))
        ranked.append({"key": row["key"], "metadata": row["metadata"], "distance": 1 - cosine})
    return sorted(ranked, key=lambda row: (row["distance"], row["key"]))


def _by_words(rows: list[dict[str, Any]], everything: list[dict[str, Any]],
              query: dict[str, str]) -> list[dict[str, Any]]:
    """BM25: a shared word counts more when few rows have it and when the row is short."""
    texts = {row["key"]: Counter(_terms(row["metadata"][query["metadataKey"]])) for row in everything}
    average = sum(sum(terms.values()) for terms in texts.values()) / (len(texts) or 1)
    rarity = {}
    for word in set(_terms(query["text"])):
        holding = sum(1 for terms in texts.values() if word in terms)
        rarity[word] = math.log(1 + (len(texts) - holding + 0.5) / (holding + 0.5))
    scored = []
    for row in rows:
        terms = texts[row["key"]]
        room = K1 * (1 - B + B * sum(terms.values()) / (average or 1))
        score = sum(weight * terms[word] * (K1 + 1) / (terms[word] + room) for word, weight in rarity.items())
        if score > 0:
            scored.append((-score, row["key"], row["metadata"]))
    return [{"key": key, "metadata": metadata} for _, key, metadata in sorted(scored, key=lambda s: s[:2])]
