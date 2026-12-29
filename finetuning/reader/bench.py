"""Serving benchmark for the question reader (plan phase 8): one vLLM server, one measured matrix.

Runs ON the GPU box (infra/finetune_evidence/run.sh), against vLLM's OpenAI-compatible server on
localhost. It is standalone on purpose: the box gets only this file and bench_prompts.json, and
needs only httpx (a vLLM dependency).

For one server (one precision, prefix caching on or off) it sweeps
  structured output {off, on}  x  concurrency {1, 2, 4, 8, 16, 32, 64}
and records, per cell: time to first token, end-to-end latency p50/p95/p99, time per output token,
output tokens per second, requests per second, the share of replies that parse as JSON, the cost
per 1,000 requests at the box's hourly price, and the break-even load against Nova Micro on demand.

    python bench.py --prompts bench_prompts.json --precision bf16 --prefix-cache on --out cells.json

The pure parts (percentiles, the summary, the cost maths, the SSE parser) are unit-tested in
tests/finetuning/test_reader_bench.py; the network part is exercised only on the box.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

# g5.xlarge on demand, ap-south-1 (AWS pricing API, read 9 Dec 2026).
BOX_PRICE_PER_HOUR = 1.208
# Nova Micro on demand, us-east-1, base and custom model alike (AWS pricing API, read 10 Dec 2026).
NOVA_MICRO_IN_PER_1K = 0.000035
NOVA_MICRO_OUT_PER_1K = 0.00014

CONCURRENCY = (1, 2, 4, 8, 16, 32, 64)
MIN_REQUESTS = 48  # per cell; a cell sends max(MIN_REQUESTS, 4 x concurrency)
WARMUP = 4  # requests before each group, not measured (fills the prefix cache, wakes the kernels)
MAX_TOKENS = 256


@dataclass
class Record:
    """One request, as the client saw it."""

    ok: bool
    ttft_s: float = 0.0
    latency_s: float = 0.0
    prompt_tokens: int = 0
    output_tokens: int = 0
    valid_json: bool = False
    error: str = ""


@dataclass
class Cell:
    precision: str
    prefix_cache: str
    structured: str
    concurrency: int
    requests: int
    ok: int
    errors: int
    wall_s: float
    ttft_ms: dict = field(default_factory=dict)
    latency_ms: dict = field(default_factory=dict)
    tpot_ms_p50: float = 0.0
    output_tokens_per_s: float = 0.0
    requests_per_s: float = 0.0
    mean_prompt_tokens: float = 0.0
    mean_output_tokens: float = 0.0
    valid_json_share: float = 0.0
    cost_per_1k_requests_usd: float = 0.0
    nova_micro_cost_per_1k_requests_usd: float = 0.0
    break_even_requests_per_s: float = 0.0


# ---------------------------------------------------------------- pure parts (unit-tested)


def percentile(values: list[float], q: float) -> float:
    """Linear-interpolated percentile, q in [0, 100]. Empty input gives 0.0."""
    if not values:
        return 0.0
    xs = sorted(values)
    if len(xs) == 1:
        return xs[0]
    pos = (len(xs) - 1) * q / 100.0
    lo = math.floor(pos)
    hi = math.ceil(pos)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def cost_per_1k_requests(requests_per_s: float, price_per_hour: float = BOX_PRICE_PER_HOUR) -> float:
    """What 1,000 requests cost on a box billed by the hour, when it serves this many per second."""
    if requests_per_s <= 0:
        return math.inf
    return price_per_hour / (requests_per_s * 3600.0) * 1000.0


def nova_cost_per_request(prompt_tokens: float, output_tokens: float) -> float:
    """Nova Micro on demand: pay per token, nothing when idle."""
    return prompt_tokens / 1000.0 * NOVA_MICRO_IN_PER_1K + output_tokens / 1000.0 * NOVA_MICRO_OUT_PER_1K


def break_even_rps(per_request_usd: float, price_per_hour: float = BOX_PRICE_PER_HOUR) -> float:
    """The steady load (requests per second) above which the hourly box is cheaper than per-token."""
    if per_request_usd <= 0:
        return math.inf
    return price_per_hour / 3600.0 / per_request_usd


def parse_sse_line(line: str) -> dict | None:
    """One line of an OpenAI-style stream: the JSON payload, or None (blank, comment, [DONE])."""
    line = line.strip()
    if not line.startswith("data:"):
        return None
    body = line[len("data:"):].strip()
    if not body or body == "[DONE]":
        return None
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return None


def is_json_object(text: str) -> bool:
    try:
        return isinstance(json.loads(text), dict)
    except (json.JSONDecodeError, TypeError):
        return False


@dataclass(frozen=True)
class Setup:
    """What one cell ran with: labels copied into the cell, and the number of requests at a time."""

    precision: str
    prefix_cache: str
    structured: str
    concurrency: int


def _percentiles(xs: list[float]) -> dict:
    """p50, p95 and p99, rounded to 0.1."""
    return {k: round(percentile(xs, q), 1) for k, q in (("p50", 50), ("p95", 95), ("p99", 99))}


def summarise(records: list[Record], wall_s: float, setup: Setup,
              price_per_hour: float = BOX_PRICE_PER_HOUR) -> Cell:
    good = [r for r in records if r.ok]
    ttft = [r.ttft_s * 1000 for r in good]
    lat = [r.latency_s * 1000 for r in good]
    tpot = [(r.latency_s - r.ttft_s) * 1000 / (r.output_tokens - 1) for r in good if r.output_tokens > 1]
    out_tokens = sum(r.output_tokens for r in good)
    rps = len(good) / wall_s if wall_s > 0 else 0.0
    mean_in = sum(r.prompt_tokens for r in good) / len(good) if good else 0.0
    mean_out = out_tokens / len(good) if good else 0.0
    nova = nova_cost_per_request(mean_in, mean_out)
    return Cell(
        precision=setup.precision, prefix_cache=setup.prefix_cache, structured=setup.structured,
        concurrency=setup.concurrency, requests=len(records), ok=len(good),
        errors=len(records) - len(good), wall_s=round(wall_s, 2),
        ttft_ms=_percentiles(ttft), latency_ms=_percentiles(lat),
        tpot_ms_p50=round(percentile(tpot, 50), 2),
        output_tokens_per_s=round(out_tokens / wall_s, 1) if wall_s > 0 else 0.0,
        requests_per_s=round(rps, 3),
        mean_prompt_tokens=round(mean_in, 1), mean_output_tokens=round(mean_out, 1),
        valid_json_share=round(sum(r.valid_json for r in good) / len(good), 3) if good else 0.0,
        cost_per_1k_requests_usd=round(cost_per_1k_requests(rps, price_per_hour), 4),
        nova_micro_cost_per_1k_requests_usd=round(nova * 1000, 4),
        break_even_requests_per_s=round(break_even_rps(nova, price_per_hour), 3),
    )


def requests_for(concurrency: int) -> int:
    return max(MIN_REQUESTS, 4 * concurrency)


# ---------------------------------------------------------------- network part (on the box)


def _body(model: str, system: str, question: str, schema: dict | None) -> dict:
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": question}],
        "temperature": 0,
        "max_tokens": MAX_TOKENS,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if schema is not None:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "read_request", "schema": schema, "strict": True},
        }
    return body


async def _one(client, url: str, body: dict) -> Record:
    start = time.perf_counter()
    first = 0.0
    text: list[str] = []
    usage: dict = {}
    try:
        async with client.stream("POST", url, json=body) as resp:
            if resp.status_code != 200:
                return Record(ok=False, error=f"HTTP {resp.status_code}: {(await resp.aread())[:200]!r}")
            async for line in resp.aiter_lines():
                chunk = parse_sse_line(line)
                if chunk is None:
                    continue
                if chunk.get("usage"):
                    usage = chunk["usage"]
                for choice in chunk.get("choices") or []:
                    piece = (choice.get("delta") or {}).get("content") or ""
                    if piece:
                        if not first:
                            first = time.perf_counter()
                        text.append(piece)
    except Exception as exc:  # noqa: BLE001 - a failed request is a measured outcome
        return Record(ok=False, error=f"{type(exc).__name__}: {exc}"[:200])
    end = time.perf_counter()
    reply = "".join(text)
    return Record(
        ok=bool(reply),
        ttft_s=(first or end) - start,
        latency_s=end - start,
        prompt_tokens=int(usage.get("prompt_tokens", 0)),
        output_tokens=int(usage.get("completion_tokens", 0)),
        valid_json=is_json_object(reply),
        error="" if reply else "empty reply",
    )


async def _cell(client, url: str, bodies: list[dict], concurrency: int) -> tuple[list[Record], float]:
    sem = asyncio.Semaphore(concurrency)

    async def run(b: dict) -> Record:
        async with sem:
            return await _one(client, url, b)

    start = time.perf_counter()
    records = await asyncio.gather(*(run(b) for b in bodies))
    return list(records), time.perf_counter() - start


async def run_matrix(args: argparse.Namespace) -> dict:
    import httpx  # on the box only (a vLLM dependency)

    prompts = json.loads(Path(args.prompts).read_text(encoding="utf-8"))
    system, schema, questions = prompts["system"], prompts["schema"], prompts["questions"]
    if args.system_file:  # the tuned reader is served with the short training prompt, not the ontology
        system = Path(args.system_file).read_text(encoding="utf-8")
    url = f"{args.base_url.rstrip('/')}/v1/chat/completions"
    levels = [int(c) for c in args.concurrency.split(",")]
    cells: list[dict] = []
    samples: dict[str, str] = {}
    limits = httpx.Limits(max_connections=max(levels) + 8, max_keepalive_connections=max(levels) + 8)
    async with httpx.AsyncClient(timeout=httpx.Timeout(300.0), limits=limits) as client:
        for structured in ("off", "on"):
            sch = schema if structured == "on" else None
            warm = [_body(args.model, system, q, sch) for q in questions[:WARMUP]]
            await _cell(client, url, warm, WARMUP)
            for c in levels:
                n = requests_for(c)
                bodies = [_body(args.model, system, questions[i % len(questions)], sch) for i in range(n)]
                records, wall = await _cell(client, url, bodies, c)
                setup = Setup(precision=args.precision, prefix_cache=args.prefix_cache,
                              structured=structured, concurrency=c)
                cell = summarise(records, wall, setup)
                cells.append(asdict(cell))
                errs = sorted({r.error for r in records if not r.ok})[:3]
                if errs:
                    cells[-1]["error_samples"] = errs
                print(json.dumps({k: cells[-1][k] for k in (
                    "precision", "prefix_cache", "structured", "concurrency", "ok", "requests_per_s",
                    "output_tokens_per_s")} | {"lat_p50": cell.latency_ms.get("p50"),
                                               "ttft_p50": cell.ttft_ms.get("p50")}), flush=True)
        # One reply per mode, kept for the evidence page (what the model actually wrote).
        for structured in ("off", "on"):
            sch = schema if structured == "on" else None
            body = _body(args.model, system, questions[0], sch) | {"stream": False}
            body.pop("stream_options", None)
            r = await client.post(url, json=body)
            samples[structured] = r.json()["choices"][0]["message"]["content"] if r.status_code == 200 else ""
    return {"question_count": len(questions), "system_chars": len(system), "cells": cells,
            "sample_replies": {"question": questions[0], **samples}}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--prompts", required=True)
    ap.add_argument("--precision", required=True, help="label only, e.g. bf16, w4a16, bf16+lora")
    ap.add_argument("--prefix-cache", required=True, choices=["on", "off"])
    ap.add_argument("--model", default="reader-base",
                    help="served model name (a LoRA module name for adapters)")
    ap.add_argument("--system-file", help="replace the prompts file's system prompt (tuned models)")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--concurrency", default=",".join(map(str, CONCURRENCY)))
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    result = asyncio.run(run_matrix(args))
    result |= {"precision": args.precision, "prefix_cache": args.prefix_cache, "model": args.model,
               "box_price_per_hour": BOX_PRICE_PER_HOUR,
               "nova_micro_per_1k": {"input": NOVA_MICRO_IN_PER_1K, "output": NOVA_MICRO_OUT_PER_1K}}
    Path(args.out).write_text(json.dumps(result, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
