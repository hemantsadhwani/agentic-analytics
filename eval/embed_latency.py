"""Embedding latency on very short queries: Titan V2 against Cohere v3, real Bedrock calls.

    AWS_PROFILE=agentic python -m eval.embed_latency --repeats 5 --out eval/results/embed_latency_<date>.json

What a chatbot pays per question is one query embedding, so this times exactly that: one
``embed([query], kind="query")`` call, measured at the client (network + service), for queries
of 1 to 6 words. Models are called in turn, round-robin, so network drift hits all of them
equally; 3 warm-up calls per model are not counted (TLS setup, connection pool).

Also timed: one batch of 20 queries, because Titan V2 takes one text per call and Cohere v3
takes up to 96. A refusal (e.g. an AWS Marketplace payment error) is recorded, not raised.
Not a CI gate; costs a fraction of a cent.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

QUERIES = ["helmet", "road frame", "lightest road frame", "Mountain-200 battery",
           "which saddle is kevlar", "taillight batteries", "bike wash",
           "how many keys cable lock", "hydration pack storage", "tights for winter riding"]
MODELS = {"titan": "amazon.titan-embed-text-v2:0", "cohere": "cohere.embed-english-v3",
          "cohere-multilingual": "cohere.embed-multilingual-v3"}
WARMUP = 3
BATCH = 20


def pct(xs: list[float], p: float) -> float:
    s = sorted(xs)
    return round(s[min(len(s) - 1, int(len(s) * p))], 1)


class Timer:
    """Times embedding calls per model; a model that refused once is not called again."""

    def __init__(self, names: list[str]) -> None:
        from agentic_reporting.data.embeddings import BedrockEmbedder
        self.embedders = {n: BedrockEmbedder(MODELS[n]) for n in names}
        self.errors: dict[str, str] = {}

    def timed(self, name: str, texts: list[str]) -> float | None:
        """Milliseconds for one embed call, or None if the model refused."""
        if name in self.errors:
            return None
        t0 = time.perf_counter()
        try:
            self.embedders[name].embed(texts, kind="query")
        except Exception as e:     # noqa: BLE001  a refusal is a result
            self.errors[name] = f"{type(e).__name__}: {str(e)[:200]}"
            print(f"  {name}: {self.errors[name]}")
            return None
        return (time.perf_counter() - t0) * 1000


def single_query_times(timer: Timer, names: list[str], repeats: int) -> dict[str, list[float]]:
    """Warm up each model, then time one-query calls round-robin over the models."""
    times: dict[str, list[float]] = {n: [] for n in names}
    for n in names:
        for _ in range(WARMUP):
            timer.timed(n, ["warm up"])
    for _ in range(repeats):
        for q in QUERIES:
            for n in names:                       # round-robin: same network moment
                ms = timer.timed(n, [q])
                if ms is not None:
                    times[n].append(ms)
    return times


def result_row(name: str, times: list[float], batch_ms: float | None, timer: Timer) -> dict[str, Any]:
    """One model's row for the JSON, printed as a table line too."""
    row: dict[str, Any] = {"model": MODELS[name], "calls": len(times),
                           "error": timer.errors.get(name)}
    if not times:
        print(f"{MODELS[name]:<34} {'-':>5}  refused: {timer.errors.get(name, '?')[:60]}")
        return row
    row |= {"p50_ms": pct(times, 0.5), "p95_ms": pct(times, 0.95),
            "mean_ms": round(statistics.mean(times), 1), "min_ms": round(min(times), 1),
            "max_ms": round(max(times), 1),
            "batch_20_ms": round(batch_ms, 1) if batch_ms else None,
            "cost_usd": round(timer.embedders[name].cost_usd, 8)}
    print(f"{MODELS[name]:<34} {len(times):>5} {row['p50_ms']:>7} {row['p95_ms']:>7} "
          f"{row['mean_ms']:>6.0f} {row['min_ms']:>6.0f} "
          f"{row['batch_20_ms'] or '-':>12}")
    return row


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--models", default="titan")
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    names = args.models.split(",")
    timer = Timer(names)
    times = single_query_times(timer, names, args.repeats)
    batch_ms = {n: timer.timed(n, QUERIES * (BATCH // len(QUERIES))) for n in names}

    out: dict[str, Any] = {"date": date.today().isoformat(), "region": "ap-south-1",
                           "queries": QUERIES, "repeats": args.repeats, "warmup": WARMUP,
                           "results": {}}
    print(f"{'model':<34} {'calls':>5} {'p50 ms':>7} {'p95 ms':>7} {'mean':>6} {'min':>6} "
          f"{'batch of 20':>12}")
    for n in names:
        out["results"][n] = result_row(n, times[n], batch_ms[n], timer)
    if args.out:
        Path(args.out).write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
        print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
