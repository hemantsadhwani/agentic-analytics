"""Build the prompts for the vLLM serving test (plan Part A, phase 8; run early on the base model).

The prompt is the "teacher" shape of the question reader: the whole governed vocabulary
(AdventureWorks metrics and entity columns, from specs/) in the system prompt, then one
question. The system prompt is the same for every request, so prefix caching can reuse it.
Questions are the product's golden chat and forecast questions, cycled by the bench.

    python -m finetuning.reader.make_bench_prompts  ->  infra/finetune_evidence/bench_prompts.json
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from finetuning.reader.schema import JSON_SCHEMA, SYSTEM_PROMPT

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "infra" / "finetune_evidence" / "bench_prompts.json"

# The typed request the reader returns (one definition: finetuning/reader/schema.py).
SCHEMA = JSON_SCHEMA


def vocabulary() -> str:
    metrics = yaml.safe_load((ROOT / "specs" / "metrics.yaml").read_text(encoding="utf-8"))["metrics"]
    ents = yaml.safe_load((ROOT / "specs" / "entities.yaml").read_text(encoding="utf-8"))["entities"]
    lines = ["METRICS (use the name exactly):"]
    for m in metrics:
        if not str(m.get("table", "")).startswith("Fact"):
            continue
        syn = ", ".join(m.get("synonyms", []) or [])
        lines.append(f"- {m['name']}: {m.get('label', '')}. {' '.join(str(m.get('description', '')).split())}"
                     + (f" Also called: {syn}." if syn else ""))
    lines.append("")
    lines.append("COLUMNS you may group by or filter on (table.column):")
    for e in ents:
        col = e.get("column")
        if col:
            up = f" (rolls up to {e['broader']})" if e.get("broader") else ""
            lines.append(f"- {col}: {e.get('label', '')}{up}")
    return "\n".join(lines)


def main() -> None:
    system = (SYSTEM_PROMPT + " Reply with one JSON object and nothing else, with keys: status, reason, "
              "metric, group_by, filters (list of {column, phrase}), time, grain, compare, rank.\n\n"
              + vocabulary())
    gold = ROOT / "eval" / "datasets" / "golden"
    chat = json.loads((gold / "chat_questions_adventureworks.json").read_text(encoding="utf-8"))
    qs = [q["question"] for q in chat["questions"]]
    fc = json.loads((gold / "chat_forecast_questions.json").read_text(encoding="utf-8"))
    qs += [q["question"] for q in (fc["questions"] if isinstance(fc, dict) else fc)]
    doc = {"system": system, "schema": SCHEMA, "questions": qs}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    print(f"{len(qs)} questions, system prompt {len(system)} chars -> {OUT}")


if __name__ == "__main__":
    main()
