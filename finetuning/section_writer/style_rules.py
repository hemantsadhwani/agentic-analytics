"""Written style rules for arm B1, built from the reviewers' edits in the TRAIN months only.

How it works, in three steps, with no model:

1. Count the reason codes of the gold (edited) examples in the train split.
2. For each reason that came up at least ``MIN_COUNT`` times, write its rule (``RULES``),
   most frequent first, with the count.
3. For ``too_long``, add the measured number: approved text was N% of the draft's length.

The file is a starting point. You may edit it by hand before running the arms; the arms
record the file's hash in their results, so a hand edit is visible. Test months are never
read here: a rule learned from test edits would be a leak.

    python -m finetuning.section_writer.style_rules --examples .finetune/data/examples.jsonl \\
        --out .finetune/data/style_rules.md

What is left out on purpose: asking a model to read the edits and write the rules. It would
find subtler rules, but it costs calls and is harder to check. Add it only if B1 shows a gap.
"""

from __future__ import annotations

import argparse
import statistics
import sys
from pathlib import Path
from typing import Any

from finetuning.section_writer import config

MIN_COUNT = 2
RULES = {
    "too_long": "Keep it short. Reviewers cut drafts{measured}. Stop when the instruction's "
                "points are covered; the word limit is a ceiling, not a target.",
    "hedging": "For a forecast, give the range in words (between the low and the high), say "
               "\"expected\" or \"forecast\", and never state a forecast as a fact.",
    "wrong_emphasis": "Lead with the largest change or the item that needs a decision; put "
                      "small details last.",
    "wording": "Use plain business words and short sentences. No filler such as \"notably\" "
               "or \"it is worth noting\".",
    "missing_point": "Cover every point the instruction asks for, in the order it asks.",
}
HEADER = "House style, learned from this team's reviewers"


def length_ratio(examples: list[dict[str, Any]]) -> float | None:
    """Median of (approved words / draft words) over the ``too_long`` edits."""
    ratios = [len(e["target_text"].split()) / len(e["draft_text"].split())
              for e in examples if e.get("reason") == "too_long" and e.get("draft_text")]
    return statistics.median(ratios) if ratios else None


def build_rules(examples: list[dict[str, Any]]) -> str:
    """The rules text from the TRAIN split's gold examples. Never reads a test example."""
    gold = [e for e in examples if e["split"] == "train" and e["grade"] == config.GOLD]
    tally: dict[str, int] = {}
    for e in gold:
        if e.get("reason") in RULES:
            tally[e["reason"]] = tally.get(e["reason"], 0) + 1
    lines = [f"{HEADER} ({len(gold)} edited sections, report months up to {config.TRAIN_LAST}):"]
    ratio = length_ratio(gold)
    for reason, n in sorted(tally.items(), key=lambda kv: (-kv[1], kv[0])):
        if n < MIN_COUNT:
            continue
        measured = (f": approved text was about {ratio:.0%} of the draft's length"
                    if reason == "too_long" and ratio else "")
        lines.append(f"- {RULES[reason].format(measured=measured)} ({n} edits: {reason})")
    if len(lines) == 1:
        lines.append("- No rule yet: too few edits. Follow the instruction and the rules above.")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    from finetuning.section_writer.dataset import read_examples
    ap = argparse.ArgumentParser(prog="python -m finetuning.section_writer.style_rules",
                                 description="Write B1's style rules from the train split's edits.")
    ap.add_argument("--examples", required=True, help="examples.jsonl from build_dataset")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    text = build_rules(read_examples(args.examples))
    Path(args.out).write_text(text, encoding="utf-8")
    print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
