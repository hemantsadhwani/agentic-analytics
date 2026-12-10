"""The go / no-go gate: may a tuned model replace the prompt? (ADR-0027, review section D6)

The experiment always runs. Promotion is what the gate decides. Three gates, each rule a
plain sentence with its numbers, PASS or FAIL, like the forecasting gate:

* **G1 data**: at least 100 reviewed sections, at least 30 of them edited, and the time split
  in place. Bronze sections do not count: no person reviewed them.
  If it fails: keep reviewing; do not train on less.
* **G2 headroom**: B2 (rules + 3 examples) still leaves a gap: under 80% of test sections
  "approved unchanged". If it fails: train once for the record, but expect no promotion.
* **G3 promotion**: FT beats B2 on edit distance by at least 20% relative; its first-pass rate
  is not lower than B0's; the golden reports show zero unverified numbers with FT; and its
  cost per passing section is not above B3's. If any fails: do not promote; ship B2, and write
  the negative result in the ADR.

Promote only if G1 and every G3 rule pass. G2 is advice about training, not a block: if FT
clears the G3 bar even with little headroom, it earned it.

    python -m finetuning.section_writer.gate --manifest .finetune/data/manifest.json \\
        --results .finetune/results.json
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from finetuning.section_writer import config


@dataclass
class Rule:
    gate: str            # G1, G2 or G3
    passed: bool
    reason: str          # one line, plain words, with the numbers

    def line(self) -> str:
        return f"{'PASS' if self.passed else 'FAIL'} {self.gate}: {self.reason}"


@dataclass
class GateResult:
    rules: list[Rule] = field(default_factory=list)
    advice: str = ""     # what to do about training
    promoted: bool = False
    ship: str = "B2"     # the writer the product should use

    def lines(self) -> list[str]:
        return [r.line() for r in self.rules] + [f"Training: {self.advice}",
                                                 f"Decision: ship {self.ship}"
                                                 + (" (FT promoted)" if self.promoted else
                                                    " (FT not promoted)")]


def _pct(x: float | None) -> str:
    return "not measured" if x is None else f"{x:.1%}"


# ------------------------------------------------------------------ G1 data
def g1(manifest: dict[str, Any]) -> list[Rule]:
    reviewed, edited = int(manifest.get("reviewed", 0)), int(manifest.get("edited", 0))
    bronze = int(manifest.get("bronze_examples", 0))
    not_counted = (f"; {bronze} bronze sections are not counted, because no person reviewed them"
                   if bronze else "")
    split = manifest.get("split") or {}
    train_m, test_m = split.get("train_months") or [], split.get("test_months") or []
    time_ok = (split.get("rule") == "time" and bool(train_m) and bool(test_m)
               and max(train_m) <= config.TRAIN_LAST and min(test_m) >= config.TEST_FIRST
               and max(test_m) <= config.TEST_LAST and not split.get("threads_in_both"))
    where = (f"train {min(train_m)} to {max(train_m)}, test {min(test_m)} to {max(test_m)}"
             if train_m and test_m else "train or test is empty")
    return [
        Rule("G1", reviewed >= config.G1_MIN_REVIEWED,
             f"{reviewed} reviewed sections (needs at least {config.G1_MIN_REVIEWED}){not_counted}"),
        Rule("G1", edited >= config.G1_MIN_EDITED,
             f"{edited} of them edited by a person (needs at least {config.G1_MIN_EDITED})"),
        Rule("G1", time_ok, f"time split: {where} (train must end by {config.TRAIN_LAST}, "
                            f"test must lie in {config.TEST_FIRST} to {config.TEST_LAST})"),
    ]


# ------------------------------------------------------------------ G2 headroom
def g2(arms: dict[str, Any]) -> Rule:
    b2 = (arms.get("B2") or {}).get("unchanged_share")
    if b2 is None:
        return Rule("G2", False, "B2 was not measured, so the headroom is unknown")
    return Rule("G2", b2 < config.G2_MAX_UNCHANGED,
                f"B2 leaves {_pct(b2)} of test sections approved unchanged "
                f"(a gap needs under {config.G2_MAX_UNCHANGED:.0%})")


# ------------------------------------------------------------------ G3 promotion
def g3(arms: dict[str, Any]) -> list[Rule]:
    ft, b0, b2, b3 = (arms.get(a) or {} for a in ("FT", "B0", "B2", "B3"))
    if not ft:
        return [Rule("G3", False, "FT was not measured (no tuned model given), so it cannot be promoted")]
    rules = []
    d_ft, d_b2 = ft.get("mean_distance"), b2.get("mean_distance")
    if d_ft is None or d_b2 is None:
        rules.append(Rule("G3", False, "edit distance of FT or B2 not measured"))
    elif d_b2 == 0:
        rules.append(Rule("G3", False, "B2 already writes the approved text word for word "
                                       "(distance 0), so nothing can beat it by 20%"))
    else:
        gain = round(1 - d_ft / d_b2, 6)       # rounded: 1 - 0.24/0.30 is 0.1999999... in floats
        rules.append(Rule("G3", gain >= config.G3_MIN_RELATIVE_GAIN,
                          f"FT edit distance {d_ft:.3f} vs B2's {d_b2:.3f}: {gain:+.1%} relative "
                          f"(needs at least {config.G3_MIN_RELATIVE_GAIN:.0%} better)"))
    f_ft, f_b0 = ft.get("first_pass_rate"), b0.get("first_pass_rate")
    rules.append(Rule("G3", f_ft is not None and f_b0 is not None and f_ft >= f_b0,
                      f"FT first-pass rate {_pct(f_ft)} vs B0's {_pct(f_b0)} (needs not lower)"))
    gu = ft.get("golden_unverified")
    rules.append(Rule("G3", gu == 0, "golden reports with FT: "
                      + ("not run (use --golden)" if gu is None else f"{gu} unverified numbers")
                      + " (needs zero)"))
    c_ft, c_b3 = ft.get("usd_per_passing_section"), b3.get("usd_per_passing_section")
    rules.append(Rule("G3", c_ft is not None and c_b3 is not None and c_ft <= c_b3,
                      f"cost per passing section: FT ${c_ft if c_ft is not None else '?'} vs "
                      f"B3's ${c_b3 if c_b3 is not None else '?'} (needs not above B3)"))
    return rules


def decide(manifest: dict[str, Any], results: dict[str, Any]) -> GateResult:
    arms = results.get("arms") or {}
    r1, r2, r3 = g1(manifest), g2(arms), g3(arms)
    data_ok = all(r.passed for r in r1)
    advice = ("keep reviewing; do not train on less" if not data_ok else
              "train" if r2.passed else
              "train once for the record (about $3, estimate), but expect no promotion")
    promoted = data_ok and all(r.passed for r in r3)
    return GateResult([*r1, r2, *r3], advice, promoted, "FT" if promoted else "B2")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m finetuning.section_writer.gate",
                                 description=__doc__.splitlines()[0])
    ap.add_argument("--manifest", required=True, help="manifest.json from build_dataset")
    ap.add_argument("--results", help="results.json from evaluate (without it: G1 only)")
    args = ap.parse_args(argv)
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    results = json.loads(Path(args.results).read_text(encoding="utf-8")) if args.results else {}
    for line in decide(manifest, results).lines():
        print(line)
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
