"""Score reader arms on a question set: the evidence for gates G0, G2 and G3 (ADR-0032).

    python -m finetuning.reader.arms --questions eval/datasets/golden/chat_plain_dev_adventureworks.json \\
        --arms teacher,gemma4b_zero,gemma4b_few,gemma4b_rag,nova_zero,nova_few,nova_rag \\
        --out eval/results/reader_g0_2026-12-10.json --max-usd 3

An arm = a model + a prompt style. Prompt styles:
* ``full``  the whole ontology (every metric and column) in the system prompt: the teacher's prompt;
* ``few``   ``full`` plus 8 worked examples from the training set (two per status, the rest by kind);
* ``rag``   the short instruction plus only the ontology lines and 4 training examples that share
            the most words with the question (the "small model + retrieval" arm);
* ``tuned`` the short instruction exactly as in training, nothing else (the tuned models).

Every reply is parsed with the product's own ``ReadRequest`` and compared with the reference
request field by field. Outcomes: ``exact``; ``abstain`` (asked back or refused when it should
have answered: a safe miss); ``wrong`` (a different reading, or an answer where a refusal was
due); ``invalid`` (no parsable request). Latency is the wall time of the call, measured here.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentic_reporting.agents.sales_chat.read_request import SYSTEM_PROMPT, ReadRequest
from finetuning.reader import config

BENCH = config.ROOT / "infra" / "finetune_evidence" / "bench_prompts.json"
JSON_HINT = (" Reply with one JSON object and nothing else, with keys: status, reason, metric, group_by, "
             "filters (list of {column, phrase}), time, grain, compare, rank.")

# USD per 1M tokens (in, out). Re-read before quoting; from the Bedrock pricing page, Dec 2026.
PRICES = {"deepseek.v3.2": (0.74, 2.22), "google.gemma-3-4b-it": (0.04, 0.08),
          "google.gemma-3-12b-it": (0.09, 0.29), "apac.amazon.nova-micro-v1:0": (0.035, 0.14),
          "tuned-nova": (0.035, 0.14), "vllm": (0.0, 0.0)}

ARMS: dict[str, tuple[str, str]] = {          # name -> (model key, prompt style)
    "teacher": ("deepseek.v3.2", "full"),
    "gemma4b_zero": ("google.gemma-3-4b-it", "full"),
    "gemma4b_few": ("google.gemma-3-4b-it", "few"),
    "gemma4b_rag": ("google.gemma-3-4b-it", "rag"),
    "nova_zero": ("apac.amazon.nova-micro-v1:0", "full"),
    "nova_few": ("apac.amazon.nova-micro-v1:0", "few"),
    "nova_rag": ("apac.amazon.nova-micro-v1:0", "rag"),
    "nova_tuned_pilot": ("tuned-nova:pilot", "tuned"),
    "nova_tuned_full": ("tuned-nova:full", "tuned"),
    "nova_tuned_full_ctx": ("tuned-nova:full", "tuned_ctx"),
    "nova_tuned_rw": ("tuned-nova:rw", "tuned_ctx"),
    "qlora_pilot": ("vllm:pilot", "tuned"),
    "qlora_full": ("vllm:full", "tuned"),
    "qlora_rw": ("vllm:rw", "tuned_ctx"),
    "qwen_few": ("vllm:base", "few"),
}


# ------------------------------------------------------------------ prompts (pure)
_WORD = re.compile(r"[a-z0-9]+")


def words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


def load_questions(path: str | Path) -> list[dict[str, Any]]:
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    items = doc["questions"] if isinstance(doc, dict) else doc
    out = []
    for q in items:
        req = q.get("request") or q.get("expected_request") or q.get("reference_request")
        if req is None:
            raise ValueError(f"{path}: question {q.get('id')} has no reference request")
        out.append({"id": q.get("id"), "question": q["question"], "request": req})
    return out


def train_examples() -> list[dict[str, Any]]:
    text = (config.DATA_DIR / "examples.jsonl").read_text(encoding="utf-8")
    rows = [json.loads(x) for x in text.splitlines() if x.strip()]
    return [r for r in rows if r["split"] == "train"]


def few_shot(train: list[dict[str, Any]], k: int = 8) -> list[dict[str, Any]]:
    """Two ask-back, two refuse, then one per answer kind: fixed, the same for every question."""
    picked: list[dict[str, Any]] = []
    for status, n in (("ask_back", 2), ("refuse", 2)):
        picked += [r for r in train if r["status"] == status][:n]
    for kind in ("combo", "rank", "compare", "group", "filter", "trend", "total"):
        if len(picked) >= k:
            break
        picked += [r for r in train if r["kind"] == kind][:1]
    return picked[:k]


def nearest(question: str, train: list[dict[str, Any]], k: int = 4) -> list[dict[str, Any]]:
    q = words(question)
    scored = sorted(train, key=lambda r: (-len(q & words(r["question"])), r["id"]))
    return scored[:k]


def full_system() -> str:
    """The teacher's prompt: instruction + whole ontology + the request's JSON schema (so the
    allowed status and reason values are stated, not guessed)."""
    bench = json.loads(BENCH.read_text(encoding="utf-8"))
    return bench["system"] + "\n\nJSON SCHEMA:\n" + json.dumps(bench["schema"], separators=(",", ":"))


def schema_text() -> str:
    return json.dumps(json.loads(BENCH.read_text(encoding="utf-8"))["schema"], separators=(",", ":"))


def ontology_lines(system_full: str) -> tuple[str, list[str]]:
    head, _, rest = system_full.partition("\n\n")
    return head, [ln for ln in rest.splitlines() if ln.startswith("- ")]


def retrieved_lines(question: str, lines: list[str], k: int = 12) -> list[str]:
    q = words(question)
    return sorted(lines, key=lambda ln: -len(q & words(ln)))[:k]


def shots(examples: list[dict[str, Any]]) -> str:
    return "\n".join(f"Q: {r['question']}\nA: {json.dumps(r['request'], separators=(',', ':'))}"
                     for r in examples)


def ctx_prompt(question: str, system_full: str) -> str:
    """The short prompt plus every governed name in compact form (metric names, then each
    table.column with a short label): the tuned model reads the names instead of memorising them.
    The same text for every question (no retrieval to miss), about 300 tokens."""
    _, lines = ontology_lines(system_full)
    metrics, columns = [], []
    for ln in lines:
        name, _, rest = ln[2:].partition(": ")
        if "." in name:
            columns.append(f"- {name}: {rest.split(' (rolls up')[0]}")
        else:
            metrics.append(name)
    return (SYSTEM_PROMPT + "\n\nMETRICS: " + ", ".join(metrics)
            + "\nCOLUMNS:\n" + "\n".join(columns))


def build_prompt(style: str, question: str, system_full: str, train: list[dict[str, Any]]) -> str:
    if style == "tuned":
        return SYSTEM_PROMPT
    if style == "tuned_ctx":
        return ctx_prompt(question, system_full)
    if style == "full":
        return system_full
    if style == "few":
        return system_full + "\n\nEXAMPLES:\n" + shots(few_shot(train))
    if style == "rag":
        _, lines = ontology_lines(system_full)
        return (SYSTEM_PROMPT + JSON_HINT + "\n\nJSON SCHEMA:\n" + schema_text()
                + "\n\nRELEVANT METRICS AND COLUMNS:\n"
                + "\n".join(retrieved_lines(question, lines)) + "\n\nSIMILAR EXAMPLES:\n"
                + shots(nearest(question, train)))
    raise ValueError(style)


# ------------------------------------------------------------------ scoring (pure)
def parse(text: str) -> ReadRequest | None:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        return ReadRequest.model_validate(json.loads(m.group(0)))
    except Exception:  # noqa: BLE001 - any parse or schema failure = invalid
        return None


_UNIT_LEN = {"day": 1, "week": 7, "month": 31, "quarter": 92, "year": 366}


def _time_key(phrase: str | None) -> tuple[str, str] | str | None:
    """The date range the product's own parser gives the phrase (same anchor both sides), so
    "previous month" and "last month" are the same reading. Unparsed words compare as text."""
    if not phrase or not phrase.strip():
        return None

    from agentic_reporting.agents.sales_chat.timeframe import resolve
    tr = resolve(phrase, config.ANCHOR)
    return (tr.start, tr.end) if tr else None


def _grain_key(grain: str | None, time_key: Any) -> str | None:
    """A grain that can only give one bucket (a month by month, 2011 by year) is no grain."""
    if not grain or not isinstance(time_key, tuple):
        return grain
    from datetime import date
    days = (date.fromisoformat(time_key[1][:10]) - date.fromisoformat(time_key[0][:10])).days + 1
    return grain if days > _UNIT_LEN.get(grain, 0) else None


def norm(req: dict[str, Any], strict: bool = False) -> tuple:
    """The reading as a comparable key. ``strict`` = the literal fields (the training convention);
    default = the meaning: time as resolved dates, single-bucket grains dropped."""
    if req.get("status") != "answer":
        return (req.get("status"),)
    rank = req.get("rank") or {}
    time = (req.get("time") or "").strip().lower() or None
    tkey = time if strict else _time_key(time)
    grain = req.get("grain") if strict else _grain_key(req.get("grain"), tkey)
    return ("answer", req.get("metric"), tuple(sorted(req.get("group_by") or [])),
            tuple(sorted((f["column"], str(f["phrase"]).strip().lower()) for f in req.get("filters") or [])),
            tkey, grain, req.get("compare"), rank.get("order"), rank.get("n"))


def outcome(expected: dict[str, Any], got: ReadRequest | None) -> str:
    if got is None:
        return "invalid"
    g = json.loads(got.to_json()) if hasattr(got, "to_json") else got.model_dump()
    if norm(g) == norm(expected):
        return "exact"
    if expected["status"] == "answer" and g["status"] != "answer":
        return "abstain"
    return "wrong"


def strict_match(expected: dict[str, Any], got: ReadRequest | None) -> bool:
    if got is None:
        return False
    g = json.loads(got.to_json()) if hasattr(got, "to_json") else got.model_dump()
    return norm(g, strict=True) == norm(expected, strict=True)


@dataclass
class Call:
    text: str
    latency_ms: float
    input_tokens: int
    output_tokens: int


def summarise(rows: list[dict[str, Any]], price: tuple[float, float]) -> dict[str, Any]:
    n = len(rows)
    count = {k: sum(r["outcome"] == k for r in rows) for k in ("exact", "abstain", "wrong", "invalid")}
    refusals = [r for r in rows if r["expected_status"] != "answer"]
    lat = sorted(r["latency_ms"] for r in rows)
    tin = sum(r["input_tokens"] for r in rows)
    tout = sum(r["output_tokens"] for r in rows)
    pct = lambda q: round(lat[min(len(lat) - 1, int(q * len(lat)))], 1) if lat else None  # noqa: E731
    return {"n": n, **count,
            "exact_rate": round(count["exact"] / n, 4) if n else None,
            "strict_rate": round(sum(bool(r.get("strict")) for r in rows) / n, 4) if n else None,
            "wrong_rate": round(count["wrong"] / n, 4) if n else None,
            "invalid_rate": round(count["invalid"] / n, 4) if n else None,
            "refusal_correct_rate": (round(sum(r["outcome"] == "exact" for r in refusals) / len(refusals), 4)
                                     if refusals else None),
            "latency_p50_ms": pct(0.5), "latency_p95_ms": pct(0.95),
            "latency_mean_ms": round(statistics.mean(lat), 1) if lat else None,
            "input_tokens_mean": round(tin / n, 1) if n else None,
            "cost_usd": round(tin / 1e6 * price[0] + tout / 1e6 * price[1], 5)}


# ------------------------------------------------------------------ callers
def bedrock_caller(model_id: str, region: str) -> Callable[[str, str], Call]:
    import boto3
    client = boto3.Session(profile_name="agentic", region_name=region).client("bedrock-runtime")

    def call(system: str, question: str) -> Call:
        t0 = time.perf_counter()
        for attempt in range(5):
            try:
                r = client.converse(modelId=model_id, system=[{"text": system}],
                                    messages=[{"role": "user", "content": [{"text": question}]}],
                                    inferenceConfig={"maxTokens": 300, "temperature": 0})
                break
            except client.exceptions.ThrottlingException:
                time.sleep(2 ** attempt)
        else:
            raise RuntimeError("throttled 5 times")
        ms = (time.perf_counter() - t0) * 1000
        text = "".join(c.get("text", "") for c in r["output"]["message"]["content"])
        u = r.get("usage", {})
        return Call(text, ms, u.get("inputTokens", 0), u.get("outputTokens", 0))
    return call


def openai_caller(base_url: str, model: str) -> Callable[[str, str], Call]:
    import urllib.request

    def call(system: str, question: str) -> Call:
        body = json.dumps({"model": model, "temperature": 0, "max_tokens": 300,
                           "messages": [{"role": "system", "content": system},
                                        {"role": "user", "content": question}]}).encode()
        req = urllib.request.Request(base_url.rstrip("/") + "/v1/chat/completions", data=body,
                                     headers={"Content-Type": "application/json"})
        t0 = time.perf_counter()
        with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310 - local vLLM endpoint
            r = json.loads(resp.read())
        ms = (time.perf_counter() - t0) * 1000
        u = r.get("usage", {})
        return Call(r["choices"][0]["message"]["content"], ms, u.get("prompt_tokens", 0),
                    u.get("completion_tokens", 0))
    return call


Caller = Callable[[str, str], Call]


@dataclass(frozen=True)
class Endpoint:
    """One arm's model: the function that calls it and its price per 1M tokens (in, out)."""

    call: Caller
    price: tuple[float, float]


@dataclass(frozen=True)
class PromptParts:
    """What every prompt style is built from: the full system prompt and the train examples."""

    system_full: str
    train: list[dict[str, Any]]


def caller_for(model_key: str, args: argparse.Namespace) -> tuple[Caller, tuple[float, float]]:
    if model_key.startswith("tuned-nova:"):
        tag = model_key.split(":", 1)[1]
        state_file = config.ROOT / "eval" / "results" / "nova_reader_state.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        return bedrock_caller(state[tag]["deployment_arn"], "us-east-1"), PRICES["tuned-nova"]
    if model_key.startswith("vllm:"):
        tag = model_key.split(":", 1)[1]
        model = args.vllm_base_model if tag == "base" else f"reader-{tag}"
        return openai_caller(args.vllm_url, model), PRICES["vllm"]
    return bedrock_caller(model_key, "ap-south-1"), PRICES[model_key]


def run_arm(name: str, questions: list[dict[str, Any]], endpoint: Endpoint, parts: PromptParts,
            budget: list[float]) -> dict[str, Any]:
    style = ARMS[name][1]
    call, price = endpoint.call, endpoint.price
    rows = []
    for q in questions:
        if budget[0] <= 0:
            raise RuntimeError("spend cap reached")
        c = call(build_prompt(style, q["question"], parts.system_full, parts.train), q["question"])
        got = parse(c.text)
        rows.append({"id": q["id"], "question": q["question"], "expected_status": q["request"]["status"],
                     "outcome": outcome(q["request"], got), "strict": strict_match(q["request"], got),
                     "reply": c.text[:400],
                     "latency_ms": round(c.latency_ms, 1), "input_tokens": c.input_tokens,
                     "output_tokens": c.output_tokens})
        budget[0] -= c.input_tokens / 1e6 * price[0] + c.output_tokens / 1e6 * price[1]
    return {"arm": name, "model": ARMS[name][0], "style": style,
            "summary": summarise(rows, price), "rows": rows}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m finetuning.reader.arms", description=__doc__.splitlines()[0])
    ap.add_argument("--questions", required=True)
    ap.add_argument("--arms", required=True, help=f"comma list of {', '.join(ARMS)}")
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-usd", type=float, default=3.0)
    ap.add_argument("--vllm-url", default="http://127.0.0.1:8000")
    ap.add_argument("--vllm-base-model", default="Qwen/Qwen3-4B-Instruct-2507")
    ap.add_argument("--once-marker", help="refuse to run if this file exists; write it after (sealed set)")
    a = ap.parse_args(argv)
    if a.once_marker and Path(a.once_marker).exists():
        print(f"refused: {a.once_marker} exists, the sealed set was already run once", file=sys.stderr)
        return 2
    questions = load_questions(a.questions)
    parts = PromptParts(system_full=full_system(), train=train_examples())
    out_path = Path(a.out)
    result = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {
        "questions": a.questions, "n": len(questions), "arms": {}}
    budget = [a.max_usd]
    for name in a.arms.split(","):
        call, price = caller_for(ARMS[name][0], a)
        r = run_arm(name, questions, Endpoint(call, price), parts, budget)
        result["arms"][name] = r
        s = r["summary"]
        print(f"{name:18s} exact {s['exact_rate']:.1%}  wrong {s['wrong_rate']:.1%}  invalid "
              f"{s['invalid_rate']:.1%}  refusals {s['refusal_correct_rate']}  p50 {s['latency_p50_ms']} ms  "
              f"in-tokens {s['input_tokens_mean']}  ${s['cost_usd']}", flush=True)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, indent=1), encoding="utf-8")
    if a.once_marker:
        Path(a.once_marker).write_text(json.dumps({"run": a.arms, "out": a.out}), encoding="utf-8")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
