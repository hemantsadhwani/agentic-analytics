"""The arms: the same test sections, five ways of writing them, one table of numbers.

| Arm | Model | Prompt |
|---|---|---|
| B0 | the product's model (Gemma 3 12B) | the current prompt, exactly as the product sends it |
| B1 | the same | B0 + the written style rules (``style_rules.md``) |
| B2 | the same | B1 + 3 approved sections of the same kind from the TRAIN months |
| B3 | a stronger model (DeepSeek V3.2) | the B1 prompt |
| FT | the tuned Nova Micro (optional) | the B0 prompt, the one it was trained on |

Per arm, on the test months only: word edit distance to the approved text, the share
"approved unchanged", the first-pass rate (the number checker, the citations and the skill
rules accept the first draft, with no repair), unverified numbers, cost and seconds per
section. One call per section and arm, no repair: a repair would hide the first-pass rate.

**No test month leaks.** B2's examples come from the train split only, and ``retrieve``
refuses (``LeakError``) any example that is not from a train month before the section it
serves. B1's rules were written from train months only (``style_rules.py``).

**FT is asked as it was trained.** Its training lines hold the drafting JSON as plain text, so
the FT arm asks for plain text and validates it against the same schema. B0 to B3 use the
product's structured call. (To serve FT in the product, the provider needs the same switch;
not built yet.)

    python -m finetuning.section_writer.evaluate --examples .finetune/data/examples.jsonl \\
        --out .finetune/results.json
    AWS_PROFILE=agentic python -m finetuning.section_writer.evaluate --examples ... \\
        --provider bedrock-converse \\
        --max-usd 0.50 --out .finetune/results.json      # B0..B3, real calls
    ... --ft-model <deployment ARN> --ft-price-in <usd/1M> --ft-price-out <usd/1M> --golden
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentic_reporting.check import RowText, check_section, row_labels
from agentic_reporting.draft import SYSTEM_PROMPT, SectionDraft, draft_max_tokens, user_message
from agentic_reporting.providers.base import validate_text
from agentic_reporting.skill_checks import SkillChecks, skill_problems
from finetuning.section_writer import config
from finetuning.section_writer.dataset import GRADE_RANK, read_examples
from finetuning.section_writer.metrics import summarise, word_distance

ARMS = ("B0", "B1", "B2", "B3", "FT")
STRONG_MODEL = "deepseek.v3.2"
EXAMPLES_MARKER = "APPROVED_EXAMPLES:"


class LeakError(AssertionError):
    """A test-month section reached a place only train months may be (a bug, never data)."""


# ------------------------------------------------------------------ prompts per arm
def system_prompt(arm: str, rules: str) -> str:
    if arm in ("B0", "FT"):
        return SYSTEM_PROMPT
    return f"{SYSTEM_PROMPT}\n\n{rules.strip()}"


def retrieve(ex: dict[str, Any], train: list[dict[str, Any]],
             k: int = config.RETRIEVED_EXAMPLES) -> list[dict[str, Any]]:
    """Up to ``k`` approved texts of the same skill and section, from the TRAIN split only.

    Gold first, then silver (bronze only when no person approved any), newest month first."""
    pool = [t for t in train if t["split"] == "train" and t["skill"] == ex["skill"]
            and t["section_id"] == ex["section_id"] and t["id"] != ex["id"]]
    pool = [t for t in pool if t["grade"] in config.REVIEWED] or pool
    pool.sort(key=lambda t: t["report_month"], reverse=True)
    pool.sort(key=lambda t: GRADE_RANK[t["grade"]])
    picked = pool[:k]
    for p in picked:
        if (p["split"] != "train" or p["report_month"] > config.TRAIN_LAST
                or p["report_month"] >= ex["report_month"]):
            raise LeakError(f"example {p['id']} ({p['report_month']}) may not serve "
                            f"{ex['id']} ({ex['report_month']})")
    return picked


def user_prompt(arm: str, ex: dict[str, Any], train: list[dict[str, Any]]) -> str:
    base = user_message(ex["section"], ex["query"])
    if arm != "B2":
        return base
    shown = retrieve(ex, train)
    if not shown:
        return base
    lines = [EXAMPLES_MARKER,
             "Approved text of this same section from earlier months. Copy the style only: "
             "their numbers are not facts for this report, and the checker rejects them."]
    lines += [f"Example ({p['report_month']}): {p['target_text']}" for p in shown]
    return "\n".join([*lines, "", base])


# ------------------------------------------------------------------ one section, one arm
def first_pass(ex: dict[str, Any], text: str, used: list[dict[str, Any]]) -> tuple[bool, int]:
    """``(passes every check, unverified numbers)`` for a draft, as the check step judges it."""
    q = ex["query"]
    labels = row_labels(q.get("columns") or [], q.get("rows") or [])
    c = check_section(text, q.get("facts") or {}, q.get("dates_ok") or [], used, RowText(labels))
    ok = c.ok
    if ok and ex.get("skill_checks"):
        ok = not skill_problems(SkillChecks.model_validate(ex["skill_checks"]), ex["section_id"],
                                text, c.matched)
    return ok, len(c.unsupported)


def score_section(arm: str, provider: Any, ex: dict[str, Any], rules: str,
                  train: list[dict[str, Any]]) -> dict[str, Any]:
    """One model call, then the checks and the distance to the approved text."""
    system, user = system_prompt(arm, rules), user_prompt(arm, ex, train)
    structured = arm != "FT"
    t0 = time.perf_counter()
    text, used, usd, failure = None, [], 0.0, None
    try:
        resp = provider.complete(system=system, messages=[{"role": "user", "content": user}],
                                 max_tokens=draft_max_tokens(ex["section"], ex["query"]),
                                 schema=SectionDraft if structured else None, cache_system=True)
        usd = float(resp.cost_usd or 0.0)
        draft = resp.parsed if structured else validate_text(SectionDraft, resp.text)
        if not isinstance(draft, SectionDraft):
            raise ValueError("reply did not parse as a SectionDraft")
        text, used = draft.text, [n.model_dump() for n in draft.numbers_used]
    except Exception as e:  # noqa: BLE001  any failure is this section's result, not a crash
        failure = f"{type(e).__name__}: {str(e)[:160]}"
    seconds = time.perf_counter() - t0
    ok, unverified = first_pass(ex, text, used) if text is not None else (False, 0)
    return {"id": ex["id"], "arm": arm, "report_month": ex["report_month"], "grade": ex["grade"],
            "failure": failure,
            "distance": None if text is None else round(word_distance(text, ex["target_text"]), 4),
            "first_pass": ok, "unverified": unverified, "usd": usd, "seconds": round(seconds, 3),
            "text": text}


# ------------------------------------------------------------------ all arms
def run_arms(examples: list[dict[str, Any]], rules: str, providers: dict[str, Any],
             max_usd: float | None = None, echo: Any = print) -> dict[str, Any]:
    """Every arm in ``providers`` on every TEST example. ``max_usd`` caps all arms together."""
    test = [e for e in examples if e["split"] == "test"]
    train = [e for e in examples if e["split"] == "train"]
    spent, stopped = 0.0, None
    arms: dict[str, Any] = {}
    rows: dict[str, list[dict[str, Any]]] = {}
    for arm in ARMS:
        if arm not in providers:
            continue
        p = providers[arm]
        rows[arm] = []
        for ex in test:
            if max_usd is not None and spent >= max_usd and spent > 0:
                stopped = f"cost cap ${max_usd:.4f} reached in arm {arm}"
                break
            r = score_section(arm, p, ex, rules, train)
            spent += r["usd"]
            rows[arm].append(r)
        arms[arm] = {"model": f"{p.name}/{p.model}", **summarise(rows[arm]),
                     "complete": len(rows[arm]) == len(test), "golden_unverified": None}
        a = arms[arm]
        echo(f"  {arm}  {a['model']:<44} dist {a['mean_distance']}  unchanged {a['unchanged_share']}"
             f"  first-pass {a['first_pass_rate']}  unverified {a['unverified_numbers']}"
             f"  ${a['usd']:.5f}")
        if stopped:
            break
    return {"schema": 1, "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "config": config.as_dict(),
            "rules_sha256": hashlib.sha256(rules.encode("utf-8")).hexdigest(),
            "test_sections": len(test), "train_sections": len(train),
            "usd": round(spent, 6), "stopped": stopped, "arms": arms, "rows": rows}


def golden_unverified(provider: Any) -> tuple[int, float]:
    """Run every skill's golden report through the real graph with ``provider`` (no gate,
    the fixture forecast store) and count the numbers published as ``[unverified]``. The graph
    uses the B0 prompt, so this is the G3 check for B0 and FT. Real calls with a real model.
    Returns ``(unverified numbers, estimated USD)``."""
    from eval.report_eval import build_forecast_store, build_sample, load_golden, report_goldens, run_once
    total, usd = 0, 0.0
    with tempfile.TemporaryDirectory(prefix="ft-golden-", ignore_cleanup_errors=True) as tmp:
        for path, skill in report_goldens():
            if skill is None:
                continue
            g = load_golden(path, skill)
            out = Path(tmp) / g["name"]
            out.mkdir()
            st = run_once(g, build_sample(g["sample"], out), out, provider,
                          build_forecast_store(g.get("forecast_store"), out))
            total += len(st.get("unverified") or [])
            usd += float((st.get("budget") or {}).get("spent_usd") or 0.0)
    return total, usd


# ------------------------------------------------------------------ CLI
def build_providers(args: argparse.Namespace) -> dict[str, Any]:
    from agentic_reporting.providers import get_provider
    from agentic_reporting.providers.fake import FactsFakeProvider
    fake = args.provider == "fake"
    out: dict[str, Any] = {}
    base = FactsFakeProvider() if fake else get_provider(args.provider, args.model)
    for arm in ("B0", "B1", "B2"):
        out[arm] = base
    out["B3"] = FactsFakeProvider() if fake else get_provider(args.provider, args.strong_model)
    if args.ft_model:
        if fake:
            out["FT"] = FactsFakeProvider()
        else:
            if args.ft_price_in is None or args.ft_price_out is None:
                raise SystemExit("--ft-model needs --ft-price-in and --ft-price-out (USD per 1M "
                                 "tokens, base Nova Micro's price from the Bedrock pricing page)")
            from agentic_reporting.providers import pricing
            from agentic_reporting.providers.converse_provider import BedrockConverseProvider
            # Custom Nova on demand is priced as base Nova (aws.amazon.com/bedrock/pricing).
            pricing.PRICES[args.ft_model] = (args.ft_price_in, args.ft_price_out, 0.0, 0.0)
            out["FT"] = BedrockConverseProvider(model=args.ft_model, region=args.ft_region)
    return {arm: p for arm, p in out.items() if arm in args.arms}


def main(argv: list[str] | None = None, providers: dict[str, Any] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m finetuning.section_writer.evaluate",
                                 description="Run the arms on the test months; write the results.")
    ap.add_argument("--examples", required=True, help="examples.jsonl from build_dataset")
    ap.add_argument("--rules", help="the style rules (default: style_rules.md beside --examples)")
    ap.add_argument("--provider", default="fake", help="fake (default, $0) or bedrock-converse")
    ap.add_argument("--model", help="B0..B2 model (default: the provider's default, Gemma 3 12B)")
    ap.add_argument("--strong-model", default=STRONG_MODEL, help="B3 model (default deepseek.v3.2)")
    ap.add_argument("--ft-model", help="the tuned model: its on-demand deployment ARN (us-east-1)")
    ap.add_argument("--ft-region", default=config.NOVA_REGION)
    ap.add_argument("--ft-price-in", type=float, help="FT input price, USD per 1M tokens")
    ap.add_argument("--ft-price-out", type=float, help="FT output price, USD per 1M tokens")
    ap.add_argument("--arms", nargs="*", default=list(ARMS), choices=ARMS)
    ap.add_argument("--golden", action="store_true",
                    help="also run the golden reports with B0 and FT (G3: zero unverified)")
    ap.add_argument("--max-usd", type=float, help="hard cap for all arms together (required "
                                                  "unless --provider fake)")
    ap.add_argument("--out", required=True, help="the results JSON to write")
    args = ap.parse_args(argv)
    if args.provider != "fake" and providers is None and not (args.max_usd and args.max_usd > 0):
        ap.error("a provider that costs money needs --max-usd above 0")
    examples = read_examples(args.examples)
    rules_path = Path(args.rules) if args.rules else Path(args.examples).with_name("style_rules.md")
    rules = rules_path.read_text(encoding="utf-8")
    providers = providers or build_providers(args)
    if "FT" in args.arms and "FT" not in providers:
        print("  FT  skipped: no --ft-model given")
    print(f"arms on {sum(e['split'] == 'test' for e in examples)} test sections "
          f"(rules {rules_path}):")
    result = run_arms(examples, rules, providers, args.max_usd)
    if args.golden:
        for arm in ("B0", "FT"):
            if arm in providers and arm in result["arms"]:
                n, usd = golden_unverified(providers[arm])
                result["arms"][arm]["golden_unverified"] = n
                result["usd"] = round(result["usd"] + usd, 6)
                print(f"  {arm}  golden reports: {n} unverified numbers")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    stop = f"; {result['stopped']}" if result["stopped"] else ""
    print(f"cost: ${result['usd']:.5f} estimated (list price){stop}")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
