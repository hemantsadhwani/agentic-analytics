"""Merge one vLLM bench run (the box's S3 results folder) into eval/results/ and print the tables.

    aws s3 cp s3://<bucket>/evidence/vllm/<run_id>/results <dir> --recursive --profile agentic
    python -m finetuning.reader.bench_collect <dir> --out eval/results/vllm_bench_base_2026-12-10.json

The tables are Markdown, ready for docs/evidence/vllm_bench.md.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def merge(folder: Path) -> dict:
    runs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("cells_*.json"))]
    meta_path = folder / "meta.json"
    gpu_path = folder / "gpu.csv"
    cells = [c for r in runs for c in r["cells"]]
    return {
        "meta": json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {},
        "gpu": gpu_path.read_text(encoding="utf-8").strip().splitlines()[-1] if gpu_path.exists() else "",
        "box_price_per_hour": runs[0]["box_price_per_hour"] if runs else None,
        "nova_micro_per_1k": runs[0]["nova_micro_per_1k"] if runs else None,
        "system_chars": runs[0]["system_chars"] if runs else None,
        "question_count": runs[0]["question_count"] if runs else None,
        "sample_replies": {f"{r['precision']}|cache-{r['prefix_cache']}": r["sample_replies"] for r in runs},
        "cells": cells,
    }


def tables(result: dict) -> str:
    head = ("| Serving | Prefix cache | JSON-guided | Concurrency | TTFT p50 ms | Latency p50 / p95 / p99 ms "
            "| Time per token ms | Output tok/s | Req/s | Valid JSON | $ per 1,000 | Errors |\n"
            "|---|---|---|---|---|---|---|---|---|---|---|---|\n")
    rows = []
    for c in result["cells"]:
        lat = c["latency_ms"]
        rows.append(
            f"| {c['precision']} | {c['prefix_cache']} | {c['structured']} | {c['concurrency']} "
            f"| {c['ttft_ms'].get('p50', 0):.0f} | {lat.get('p50', 0):.0f} / {lat.get('p95', 0):.0f} / "
            f"{lat.get('p99', 0):.0f} | {c['tpot_ms_p50']:.1f} | {c['output_tokens_per_s']:.0f} "
            f"| {c['requests_per_s']:.2f} | {c['valid_json_share']:.0%} "
            f"| {c['cost_per_1k_requests_usd']:.3f} | {c['errors']} |")
    return head + "\n".join(rows) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("folder")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    result = merge(Path(args.folder))
    Path(args.out).write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(tables(result))


if __name__ == "__main__":
    main()
