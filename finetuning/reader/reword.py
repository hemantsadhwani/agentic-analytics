"""Rewording pass (plan phase 5): a large model rewrites the generator's template questions in
the plain words people type; code keeps a rewrite only if the SAME label still checks.

Why: the tuned model learned the templates. On plain-words questions it invents filters
("bought online" read as a filter instead of the internet metric) and misreads metrics.

Checks on each rewrite (all code, no model):
* ``verify.check`` passes with the original label (filter values, time phrase, comparison,
  grain and rank size all still read the same by the product's own parsers);
* the metric's channel and measure still show in the words (``metric_words_ok``): an internet
  metric keeps an online word, a units metric keeps a units word and names no other measure;
* it differs from the original.
Rows that fail keep their original wording. Ask-back rows are never reworded (a rewrite could
name a metric and change the right answer). Only train rows are read; dev and sealed sets never.

    python -m finetuning.reader.reword            # writes data/reader/reworded.jsonl (~$4 cap)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from agentic_reporting.agents.sales_chat.metric_words import metric_words_ok
from finetuning.reader import config, verify
from finetuning.reader import vocab as vocab_mod
from finetuning.reader.schema import ReadRequest

MODEL = "deepseek.v3.2"
REGION = "ap-south-1"
PRICE = (0.74, 2.22)                 # USD per 1M tokens in / out (AWS pricing page, Dec 2026)
BATCH = 20
OUT = config.DATA_DIR / "reworded.jsonl"

GROUP_CUE = (r"\beach\b|\bper\b|\bby\b|\bevery\b|\bacross\b|\bsplit\b|break|\bwhich\b|\btop\b|"
             r"\bbottom\b|lowest|highest|\bmost\b|\bleast\b|\bbest\b|\bworst\b|\blist\b|"
             r"\bsmallest\b|\bbiggest\b|\blargest\b|\bwhat are\b")
NOT_A_QUESTION = r"\bi cannot\b|\bi can't\b|\bsorry\b|\bunable to\b|\bi'm not able\b"


def group_words_ok(question: str, group_by: list[str], vocab: Any) -> bool:
    """Every breakdown column is still named (one of its words), with a breakdown cue."""
    q = question.lower()
    if not group_by:
        return True
    if re.search(GROUP_CUE, q) is None:
        return False
    for col in group_by:
        c = vocab.columns[col]
        forms = {w for pair in (c.words + c.heldout_words) for w in pair if w}
        if not any(re.search(r"\b" + re.escape(w.lower()), q) for w in forms):
            return False
    return True

SYSTEM = """You rewrite sales questions the way a busy manager types them into a chat box.
For each item, write ONE new question with the same meaning and the same answer.
Rules:
- Keep every phrase listed in "keep" exactly as written (same words, same order, any case).
- Change everything else: word order, verbs, everyday words for the measure ("revenue",
  "turnover", "how much did we make", "units shifted", "profit"), questions vs commands.
- Keep the sales channel clear if the original has one (online/web vs resellers/dealers).
- Never add a new filter, place, product, date, number, comparison or breakdown.
- Items marked "refuse" are requests our assistant will decline. Do NOT answer or decline them
  yourself: rewrite the user's request in new words, keeping what it asks for.
Reply with only a JSON list of strings, one per item, in the same order."""


def keep_phrases(req: dict[str, Any]) -> list[str]:
    keep = [f["phrase"] for f in req.get("filters") or []]
    if req.get("time"):
        keep.append(req["time"])
    if req.get("rank"):
        keep.append(str(req["rank"]["n"]))
    return keep


def accept(original: str, new: str, row: dict[str, Any], vocab: Any) -> str | None:
    """None when the rewrite is kept, else the reason it is dropped."""
    if not new or new.strip().lower() == original.strip().lower():
        return "same as the original"
    if re.search(NOT_A_QUESTION, new.lower()):
        return "a reply, not a question"
    req = ReadRequest.model_validate(row["request"])
    reason = verify.check(new, req, vocab)
    if reason:
        return reason
    if row["status"] == "answer" and not metric_words_ok(new, row["request"]["metric"]):
        return "metric words changed"
    if not group_words_ok(new, row["request"]["group_by"], vocab):
        return "breakdown dropped"
    return None


def _client():
    import boto3
    return boto3.Session(profile_name="agentic", region_name=REGION).client("bedrock-runtime")


def reword_batch(client: Any, rows: list[dict[str, Any]]) -> tuple[list[str], int, int]:
    items = [{"question": r["question"], "keep": keep_phrases(r["request"]),
              "refuse": r["status"] == "refuse"} for r in rows]
    for attempt in range(4):
        try:
            resp = client.converse(
                modelId=MODEL, system=[{"text": SYSTEM}],
                messages=[{"role": "user", "content": [{"text": json.dumps(items, ensure_ascii=False)}]}],
                inferenceConfig={"temperature": 0.7, "maxTokens": 4000})
            text = resp["output"]["message"]["content"][0]["text"]
            m = re.search(r"\[.*\]", text, re.S)
            out = json.loads(m.group(0)) if m else []
            if len(out) != len(rows):
                raise ValueError(f"{len(out)} rewrites for {len(rows)} items")
            u = resp["usage"]
            return [str(x) for x in out], u["inputTokens"], u["outputTokens"]
        except Exception as e:  # noqa: BLE001 - throttling or a bad reply: retry, then give up
            if attempt == 3:
                print(f"  batch failed: {e}", file=sys.stderr)
                return [""] * len(rows), 0, 0
            import time
            time.sleep(2 * (attempt + 1))
    return [""] * len(rows), 0, 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--max-usd", type=float, default=4.0)
    ap.add_argument("--threads", type=int, default=12)
    ap.add_argument("--limit", type=int, default=0, help="first N train rows only (smoke test)")
    a = ap.parse_args(argv)

    text = (config.DATA_DIR / "examples.jsonl").read_text(encoding="utf-8")
    rows = [json.loads(x) for x in text.splitlines() if x.strip()]
    train = [r for r in rows if r["split"] == "train"]
    if a.limit:
        train = train[: a.limit]
    todo = [i for i, r in enumerate(train) if r["status"] != "ask_back"]
    batches = [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]
    vocab = vocab_mod.load()
    client = _client()
    lock = threading.Lock()
    spent = [0.0]
    new_q: dict[int, str] = {}

    def run(idx: list[int]) -> None:
        if spent[0] > a.max_usd:
            return
        texts, tin, tout = reword_batch(client, [train[i] for i in idx])
        with lock:
            spent[0] += tin / 1e6 * PRICE[0] + tout / 1e6 * PRICE[1]
            for i, t in zip(idx, texts, strict=True):
                new_q[i] = t

    with ThreadPoolExecutor(a.threads) as pool:
        for n, _ in enumerate(pool.map(run, batches), 1):
            if n % 25 == 0:
                print(f"  {n}/{len(batches)} batches, ${spent[0]:.2f}", flush=True)

    kept, reasons = 0, {}
    with OUT.open("w", encoding="utf-8") as f:
        for i, r in enumerate(train):
            cand = new_q.get(i, "")
            why = accept(r["question"], cand, r, vocab) if i in new_q else "not reworded"
            out = dict(r, original_question=r["question"], reworded=why is None)
            if why is None:
                out["question"] = cand
                kept += 1
            else:
                reasons[why] = reasons.get(why, 0) + 1
            f.write(json.dumps(out, ensure_ascii=False) + "\n")
    print(json.dumps({"train_rows": len(train), "sent": len(todo), "kept": kept,
                      "dropped": reasons, "cost_usd": round(spent[0], 3), "out": str(OUT)}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
