"""The question reader's gates, G0 to G3 (ADR-0032). Thresholds are fixed here and in the ADR
before any tuned model is scored; changing one is an ADR change, not a code tweak.

    python -m finetuning.reader.gate g0 --results eval/results/reader_g0_2026-12-10.json [--matcher M.json]
    python -m finetuning.reader.gate g1
    python -m finetuning.reader.gate g2 --results <dev results with the pilot arms>
    python -m finetuning.reader.gate g3 --results <sealed results> [--golden-ok]

Exit code 0 = PASS, 1 = FAIL. Each run prints one line per rule and a decision line.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from finetuning.reader import config

UNTUNED_SMALL = ("gemma4b_zero", "gemma4b_few", "gemma4b_rag", "nova_zero", "nova_few", "nova_rag",
                 "qwen_few")
TUNED = ("nova_tuned_pilot", "nova_tuned_full", "nova_tuned_rw", "qlora_pilot", "qlora_full", "qlora_rw")

# G0: is there a gap worth training for?
G0_MATCHER_MISS_MIN = 0.20      # today's word matcher leaves >= 20% unread or misread
G0_TEACHER_MIN = 0.90           # REPORTED ONLY since 10 Dec (amended, ADR-0032): teacher read 73.3%
G0_SMALL_TRAIL_MIN = 0.10       # best untuned small arm trails the teacher by >= 10 points ...
G0_SMALL_WRONG_MAX = 0.02       # ... or gives > 2% wrong readings
# G2: does training help at 1,000 examples? (the 300-example point was dropped on 10 Dec, Hemant)
G2_GAIN_MIN = 0.05
G2_INVALID_MAX = 0.01
# G3: promotion, on the sealed set, run once
G3_TEACHER_SLACK = 0.02
G3_WRONG_MAX = 0.01
G3_SMALL_GAIN_MIN = 0.05
G3_REFUSAL_MIN = 0.90
G3_P50_RATIO_MAX = 0.5
G3_TOKENS_RATIO_MAX = 0.3
# G3 AMENDED 10 Dec 2026 (Hemant, before the sealed run; ADR-0032 "Amendment 2"): judged as users see
# it, after the product's code checks (a failed check falls back to today's answer). The frozen rules
# above are still printed as INFO lines.
G3A_WRONG_AFTER_MAX = 0.02          # wrong after checks <= 2% and <= the teacher's after-check rate
G3A_REFUSAL_LEAK_MAX = 0.02         # refusal / ask-back questions answered after checks, share of all
G3A_P50_RATIO_MAX = 1.0             # median latency <= the teacher's (the tuned model runs in us-east-1)


@dataclass
class Rule:
    name: str
    ok: bool
    detail: str

    def line(self) -> str:
        return f"{'PASS' if self.ok else 'FAIL'}  {self.name}: {self.detail}"


def _s(results: dict[str, Any], arm: str) -> dict[str, Any]:
    return results["arms"][arm]["summary"]


def best_small(results: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    arms = [a for a in UNTUNED_SMALL if a in results["arms"]]
    if not arms:
        raise ValueError("no untuned small arm in the results")
    name = max(arms, key=lambda a: (_s(results, a)["exact_rate"], -_s(results, a)["wrong_rate"]))
    return name, _s(results, name)


def g0(results: dict[str, Any], matcher_miss: float | None) -> list[Rule]:
    t = _s(results, "teacher")
    name, b = best_small(results)
    print(f"  INFO  teacher {t['exact_rate']:.1%} (frozen bar {G0_TEACHER_MIN:.0%}; amended 10 Dec, "
          "ADR-0032: learnability is proved at G2 by the tuned pilot beating the teacher instead)")
    rules = [Rule("small models need training",
                  (t["exact_rate"] - b["exact_rate"] >= G0_SMALL_TRAIL_MIN
                   or b["wrong_rate"] > G0_SMALL_WRONG_MAX),
                  f"best untuned small = {name} {b['exact_rate']:.1%} (wrong {b['wrong_rate']:.1%}); "
                  f"trails teacher by {t['exact_rate'] - b['exact_rate']:.1%}")]
    if matcher_miss is not None:
        rules.append(Rule("today's matcher misses enough", matcher_miss >= G0_MATCHER_MISS_MIN,
                          f"matcher unread or misread {matcher_miss:.1%} >= {G0_MATCHER_MISS_MIN:.0%}"))
    return rules


def g1() -> list[Rule]:
    m = json.loads((config.DATA_DIR / "manifest.json").read_text(encoding="utf-8"))
    return [Rule(r["rule"], bool(r["pass"]), str(r["value"])) for r in m["g1_data_gate"]["rules"]]


def g2(results: dict[str, Any]) -> list[Rule]:
    name, b = best_small(results)
    rules = []
    for arm in ("nova_tuned_pilot", "qlora_pilot"):
        if arm not in results["arms"]:
            continue
        s = _s(results, arm)
        rules.append(Rule(f"{arm} beats the best untuned small arm",
                          s["exact_rate"] - b["exact_rate"] >= G2_GAIN_MIN,
                          f"{s['exact_rate']:.1%} vs {name} {b['exact_rate']:.1%} (need +{G2_GAIN_MIN:.0%})"))
        t = _s(results, "teacher")
        rules.append(Rule(f"{arm} beats the teacher (G0 amendment)", s["exact_rate"] > t["exact_rate"],
                          f"{s['exact_rate']:.1%} > teacher {t['exact_rate']:.1%}"))
        rules.append(Rule(f"{arm} invalid output", s["invalid_rate"] <= G2_INVALID_MAX,
                          f"{s['invalid_rate']:.1%} <= {G2_INVALID_MAX:.0%}"))
    return rules


def g3_arm(results: dict[str, Any], arm: str, golden_ok: bool | None) -> list[Rule]:
    t = _s(results, "teacher")
    s = _s(results, arm)
    name, b = best_small(results)
    rules = [
        Rule("exact vs teacher", s["exact_rate"] >= t["exact_rate"] - G3_TEACHER_SLACK,
             f"{s['exact_rate']:.1%} >= teacher {t['exact_rate']:.1%} - {G3_TEACHER_SLACK:.0%}"),
        Rule("wrong readings", s["wrong_rate"] <= G3_WRONG_MAX and s["wrong_rate"] <= t["wrong_rate"],
             f"{s['wrong_rate']:.1%} <= {G3_WRONG_MAX:.0%} and <= teacher {t['wrong_rate']:.1%}"),
        Rule("beats untuned small", s["exact_rate"] - b["exact_rate"] >= G3_SMALL_GAIN_MIN,
             f"{s['exact_rate']:.1%} vs {name} {b['exact_rate']:.1%} (need +{G3_SMALL_GAIN_MIN:.0%})"),
        Rule("correct refusals", (s["refusal_correct_rate"] or 0) >= G3_REFUSAL_MIN,
             f"{s['refusal_correct_rate']} >= {G3_REFUSAL_MIN:.0%}"),
        Rule("latency p50", s["latency_p50_ms"] <= G3_P50_RATIO_MAX * t["latency_p50_ms"],
             f"{s['latency_p50_ms']} ms <= {G3_P50_RATIO_MAX} x teacher {t['latency_p50_ms']} ms"),
        Rule("input tokens", s["input_tokens_mean"] <= G3_TOKENS_RATIO_MAX * t["input_tokens_mean"],
             f"{s['input_tokens_mean']} <= {G3_TOKENS_RATIO_MAX} x teacher {t['input_tokens_mean']}"),
    ]
    if golden_ok is not None:
        rules.append(Rule("golden 27/27 through the dev API", golden_ok, "chat_eval --url <dev>"))
    return rules


def after_checks(results: dict[str, Any], arm: str) -> dict[str, float]:
    """Wrong and refusal-leak rates once the product's own checks (reader.check_request) run: a
    reading that fails a check falls back to today's answer, so it is not wrong."""
    from agentic_reporting.agents.sales_chat.chat import knowledge
    from agentic_reporting.agents.sales_chat.reader import check_request
    from finetuning.reader import arms as arms_mod
    g, idx = knowledge(config.WAREHOUSE)
    rows = results["arms"][arm]["rows"]
    wrong = leak = 0
    for x in rows:
        got = arms_mod.parse(x["reply"])
        passes = (got is not None and got.status == "answer"
                  and not check_request(x["question"], got, g, idx))
        if x["expected_status"] != "answer":
            leak += passes
        elif x["outcome"] == "wrong" and passes:
            wrong += 1
    n = len(rows)
    return {"wrong_after": wrong / n, "refusal_leak": leak / n}


def g3_amended(results: dict[str, Any], arm: str, golden_ok: bool | None) -> list[Rule]:
    t = _s(results, "teacher")
    s = _s(results, arm)
    name, b = best_small(results)
    a, ta = after_checks(results, arm), after_checks(results, "teacher")
    for r in g3_arm(results, arm, None):
        if r.name in ("wrong readings", "correct refusals", "latency p50"):
            print(f"  INFO  frozen rule {r.line()}")
    rules = [
        Rule("exact vs teacher", s["exact_rate"] >= t["exact_rate"] - G3_TEACHER_SLACK,
             f"{s['exact_rate']:.1%} >= teacher {t['exact_rate']:.1%} - {G3_TEACHER_SLACK:.0%}"),
        Rule("wrong after the product's checks",
             a["wrong_after"] <= G3A_WRONG_AFTER_MAX and a["wrong_after"] <= ta["wrong_after"],
             f"{a['wrong_after']:.1%} <= {G3A_WRONG_AFTER_MAX:.0%} and <= teacher {ta['wrong_after']:.1%}"),
        Rule("beats untuned small", s["exact_rate"] - b["exact_rate"] >= G3_SMALL_GAIN_MIN,
             f"{s['exact_rate']:.1%} vs {name} {b['exact_rate']:.1%} (need +{G3_SMALL_GAIN_MIN:.0%})"),
        Rule("refusal questions answered after checks", a["refusal_leak"] <= G3A_REFUSAL_LEAK_MAX,
             f"{a['refusal_leak']:.1%} of all questions <= {G3A_REFUSAL_LEAK_MAX:.0%}"),
        Rule("latency p50", s["latency_p50_ms"] <= G3A_P50_RATIO_MAX * t["latency_p50_ms"],
             f"{s['latency_p50_ms']} ms <= teacher {t['latency_p50_ms']} ms"),
        Rule("input tokens", s["input_tokens_mean"] <= G3_TOKENS_RATIO_MAX * t["input_tokens_mean"],
             f"{s['input_tokens_mean']} <= {G3_TOKENS_RATIO_MAX} x teacher {t['input_tokens_mean']}"),
    ]
    if golden_ok is not None:
        rules.append(Rule("golden 27/27 through the dev API", golden_ok, "chat_eval --url <dev>"))
    return rules


def report(title: str, rules: list[Rule]) -> bool:
    print(title)
    for r in rules:
        print("  " + r.line())
    ok = all(r.ok for r in rules) and bool(rules)
    print(f"  Decision: {'PASS' if ok else 'FAIL'}")
    return ok


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m finetuning.reader.gate", description=__doc__.splitlines()[0])
    ap.add_argument("gate", choices=["g0", "g1", "g2", "g3"])
    ap.add_argument("--results")
    ap.add_argument("--matcher-miss", type=float, help="share of dev questions today's matcher misses")
    ap.add_argument("--golden-ok", choices=["yes", "no"])
    ap.add_argument("--arm", default="nova_tuned_full")
    a = ap.parse_args(argv)
    if a.gate == "g1":
        return 0 if report("G1 data", g1()) else 1
    results = json.loads(Path(a.results).read_text(encoding="utf-8"))
    if a.gate == "g0":
        ok = report("G0 gap check", g0(results, a.matcher_miss))
    elif a.gate == "g2":
        ok = report("G2 pilot", g2(results))
    else:
        golden = None if a.golden_ok is None else a.golden_ok == "yes"
        ok = report(f"G3 promotion (amended 10 Dec): {a.arm}", g3_amended(results, a.arm, golden))
    return 0 if ok else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
