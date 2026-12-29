"""Pack what the adapter run needs to score the QLoRA arms ON the box (finetuning/reader/arms.py).

    python infra/finetune_evidence/pack_bundle.py      # -> infra/finetune_evidence/build/reader_bundle.tgz

Only light code (pydantic + stdlib), the training examples (for the few-shot arm) and the DEV
questions. The sealed set is never packed: it reaches the box only when the G3 run is ordered
(control/ prefix, see run.sh), and arms.py's --once-marker guards it there too.
"""

from __future__ import annotations

import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "infra" / "finetune_evidence" / "build" / "reader_bundle.tgz"
FILES = [
    "agentic_reporting/__init__.py",       # docstring + version only (checked)
    "agentic_reporting/agents/__init__.py",                    # docstring only
    "agentic_reporting/agents/sales_chat/__init__.py",         # docstring only
    "agentic_reporting/agents/sales_chat/read_request.py",   # pydantic
    "agentic_reporting/agents/sales_chat/timeframe.py",      # stdlib
    "finetuning/__init__.py",
    "finetuning/reader/__init__.py",
    "finetuning/reader/config.py",
    "finetuning/reader/arms.py",
    "finetuning/data/reader/examples.jsonl",
    "infra/finetune_evidence/bench_prompts.json",
    "eval/datasets/golden/chat_plain_dev_adventureworks.json",
]
NEVER = ("chat_plain_final_adventureworks", "chat_plain_final2_adventureworks")


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(OUT, "w:gz") as tar:
        for rel in FILES:
            assert not any(n in rel for n in NEVER), "a sealed set is never packed"
            tar.add(ROOT / rel, arcname=rel)
    print(OUT, OUT.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
