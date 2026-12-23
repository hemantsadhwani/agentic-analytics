"""Time and recall of both document indexes at growing sizes: SQLite against Postgres (ADR-0040).

    python -m eval.doc_index_bench --index-url postgresql://... [--sizes 118,1000,5000,15000] [--out FILE]

No model is called: the vectors are made up (512 numbers, 200 topics), the size Titan returns.
Real documents group differently, so read the times and the shape, not the last digit. The time is
one whole ``retrieve`` (filter, both searches, fusion), median of the questions; the question's
embedding is not in it. SQLite compares every vector, so its list is the truth ``recall`` is counted
against: how many of its 20 nearest chunks Postgres returned.

Two searches per size: ``open`` (the caller may see 99 of 100 chunks) and ``narrow`` (the question
names a product that 1 chunk in 500 is about). Takes about a minute; most of it fills the Postgres
index one row at a time, as the product does.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from agentic_reporting.doc_index import DocIndex
from agentic_reporting.doc_index_pg import EXACT_ROWS, PostgresDocIndex
from agentic_reporting.doc_search import CANDIDATES, SearchScope
from agentic_reporting.documents import Chunk

DIM, TOPICS, PRODUCTS, QUESTIONS = 512, 200, 500, 10
PRODUCT = "DimProduct.ModelName"
SCOPES = {"open": SearchScope(), "narrow": SearchScope(entities={PRODUCT: ["product 7"]})}
EVERY_HIT = 2 * CANDIDATES            # both lists in full: no vector hit is cut off by the fusion


class TopicEmbedder:
    """Made-up vectors: a topic's direction plus noise. The text ``... topic 12`` picks the topic."""

    model_id, dim, tokens, cost_usd = "synthetic-topics", DIM, 0, 0.0

    def __init__(self) -> None:
        self.draw = random.Random(7)
        self.topics = [self._noise() for _ in range(TOPICS)]

    def _noise(self) -> list[float]:
        return [self.draw.gauss(0, 1) for _ in range(DIM)]

    def _one(self, text: str) -> list[float]:
        topic = self.topics[int(text.rsplit(" ", 1)[1])]
        mixed = [t + 0.8 * n for t, n in zip(topic, self._noise(), strict=True)]
        length = math.sqrt(sum(x * x for x in mixed))
        return [x / length for x in mixed]

    def embed(self, texts: list[str], kind: str) -> list[list[float]]:
        return [self._one(text) for text in texts]

    def embed_with_cost(self, texts: list[str], kind: str) -> tuple[list[list[float]], float]:
        return self.embed(texts, kind), 0.0


class SameQuestion(TopicEmbedder):
    """Returns stored vectors, so both indexes are asked with exactly the same question."""

    def __init__(self, vectors: dict[str, list[float]]) -> None:
        self.vectors = vectors

    def _one(self, text: str) -> list[float]:
        return self.vectors[text]


def make_chunks(count: int) -> list[Chunk]:
    draw = random.Random(3)
    chunks = []
    for number in range(count):
        words = " ".join(f"word{draw.randrange(3000)}" for _ in range(40))
        meta = {"readers": ["finance"]} if number % 100 == 0 else {}
        chunks.append(Chunk(f"c:{number:06d}", "bench", f"Note {number}",
                            f"{words} topic {draw.randrange(TOPICS)}",
                            {PRODUCT: f"product {number % PRODUCTS}"}, meta))
    return chunks


def ask(index: Any, questions: list[str], scope: SearchScope) -> tuple[float, list[set[str]]]:
    """The median time of one search in milliseconds, and each question's nearest chunks."""
    times, nearest = [], []
    index.retrieve(questions[0], scope=scope)             # the first search fills SQLite's cache
    for question in questions:
        start = time.perf_counter()
        found = index.retrieve(question, k=EVERY_HIT, scope=scope)
        times.append((time.perf_counter() - start) * 1000)
        nearest.append({hit.chunk.id for hit in found.hits if hit.vector_rank})
    return round(statistics.median(times), 1), nearest


def measure(indexes: tuple[Any, Any], size: int, questions: list[str]) -> list[dict[str, Any]]:
    rows = []
    for name, scope in SCOPES.items():
        (sqlite_ms, truth), (postgres_ms, got) = (ask(index, questions, scope) for index in indexes)
        wanted = sum(len(ids) for ids in truth)
        rows.append({"chunks": size, "search": name, "sqlite_ms": sqlite_ms, "postgres_ms": postgres_ms,
                     "recall": round(sum(len(a & b) for a, b in zip(truth, got, strict=True)) / wanted, 3)
                     if wanted else None})
    return rows


def run(url: str, sizes: list[int]) -> list[dict[str, Any]]:
    embedder = TopicEmbedder()
    chunks = make_chunks(max(sizes))
    questions = [f"word{n} word{n + 50} topic {n * 7}" for n in range(QUESTIONS)]
    asked = SameQuestion({question: embedder._one(question) for question in questions})
    vectors = SameQuestion({chunk.body: embedder._one(chunk.body) for chunk in chunks})
    rows = []
    with tempfile.TemporaryDirectory(prefix="doc-bench-", ignore_cleanup_errors=True) as folder:
        sqlite = DocIndex(Path(folder) / "bench.sqlite", vectors)
        postgres = PostgresDocIndex(url, f"bench_{uuid.uuid4().hex[:12]}", vectors)
        try:
            for size in sorted(sizes):
                for index in (sqlite, postgres):
                    index.embedder = vectors
                    index.sync(chunks[:size])             # grows the same index
                    index.embedder = asked
                rows += measure((sqlite, postgres), size, questions)
        finally:
            sqlite.close()
            postgres.drop()
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--index-url", required=True, help="a throwaway Postgres with pgvector")
    parser.add_argument("--sizes", default="118,1000,5000,15000")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    rows = run(args.index_url, [int(size) for size in args.sizes.split(",")])
    print(f"{'chunks':>7} {'search':<7} {'SQLite ms':>10} {'Postgres ms':>12} {'recall@20':>10}")
    for row in rows:
        print(f"{row['chunks']:>7} {row['search']:<7} {row['sqlite_ms']:>10} {row['postgres_ms']:>12} "
              f"{row['recall']!s:>10}")
    if args.out:
        result = {"dim": DIM, "questions": QUESTIONS, "exact_up_to_rows": EXACT_ROWS, "rows": rows}
        Path(args.out).write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
