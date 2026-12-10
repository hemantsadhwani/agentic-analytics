"""CLI: build the fine-tuning data set from reviewed sections (and bronze, if asked).

    python -m finetuning.section_writer.build_dataset --reviews .finetune/reviews.jsonl --out .finetune/data
    python -m finetuning.section_writer.build_dataset \\
        --store sqlite:///.agentic_reporting/state.sqlite --out ...
    python -m finetuning.section_writer.build_dataset --reviews ... --bronze-file .finetune/bronze.jsonl \\
        --bronze train --out .finetune/data

Reads rows from JSONL files (``python -m agentic_reporting.reviews export``, ``bronze.jsonl``)
and/or straight from a state store, then writes into ``--out``:

* ``train.jsonl``, ``test.jsonl``: the Nova chat format, one example per line;
* ``examples.jsonl``: the same examples with their grade, month and target (the arms read it);
* ``style_rules.md``: B1's rules, from the train split's edits only;
* ``manifest.json``: counts per grade and split, every dropped row with its reason, hashes.

``--bronze off`` (the default) leaves bronze out; ``train`` adds it to train only, the review's
"use bronze only if volume is short"; ``all`` also tests on it (a dry run of the arms when no
person has reviewed anything yet). Bronze never counts as reviewed at the gate.
No network, no model: plain files in, plain files out.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

from agentic_reporting import reviews
from finetuning.section_writer import dataset
from finetuning.section_writer.style_rules import build_rules


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m finetuning.section_writer.build_dataset",
                                 description=__doc__.splitlines()[0])
    ap.add_argument("--reviews", action="append", default=[], metavar="JSONL",
                    help="an export of gate reviews (repeatable)")
    ap.add_argument("--store", help="also read the gate reviews from this state store URL")
    ap.add_argument("--bronze-file", action="append", default=[], metavar="JSONL",
                    help="bronze.jsonl from finetuning.section_writer.bronze (repeatable)")
    ap.add_argument("--bronze", choices=dataset.BRONZE_MODES, default="off",
                    help="off (default), train (add bronze to train only) or all")
    ap.add_argument("--out", required=True, help="output folder")
    args = ap.parse_args(argv)

    rows, inputs = [], []
    for path in [*args.reviews, *args.bronze_file]:
        got = reviews.read_jsonl(path)
        rows += got
        inputs.append({"path": str(path), "rows": len(got),
                       "sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest()})
    if args.store:
        from agentic_reporting.store import open_store
        got = [r for rec in reviews.all_reviews(open_store(args.store)) for r in reviews.flatten(rec)]
        rows += got
        inputs.append({"path": args.store, "rows": len(got)})
    if not rows:
        ap.error("no rows: give --reviews, --bronze-file or --store")

    examples, dropped = dataset.build(rows, args.bronze)
    manifest = dataset.write(args.out, examples, dropped, inputs, args.bronze)
    (Path(args.out) / "style_rules.md").write_text(build_rules(examples), encoding="utf-8")

    c = manifest["counts"]
    print(f"read {len(rows)} rows from {len(inputs)} input(s)")
    for split in ("train", "test"):
        print(f"  {split:<5} {c[split]['total']:>4}  (gold {c[split]['gold']}, silver "
              f"{c[split]['silver']}, bronze {c[split]['bronze']})  months "
              f"{', '.join(manifest['split'][f'{split}_months']) or '-'}")
    print(f"  dropped {manifest['dropped']['count']}: " + (", ".join(
        f"{why} {n}" for why, n in manifest["dropped"]["by_reason"].items()) or "none"))
    print(f"  reviewed {manifest['reviewed']} (edited {manifest['edited']}); "
          f"bronze {manifest['bronze_examples']} (never counted as reviewed)")
    print(f"wrote {args.out}/train.jsonl, test.jsonl, examples.jsonl, style_rules.md, manifest.json "
          f"(content sha256 {manifest['content_sha256'][:12]})")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
