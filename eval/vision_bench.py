"""Which vision model reads the scan and captions the pictures? Real Bedrock calls; not a CI gate.

    python -m eval.vision_bench --models qwen.qwen3-vl-235b-a22b,apac.amazon.nova-lite-v1:0 \\
        --max-usd 0.10 --date 2026-12-16

The rule was fixed before the first call and is read from the question file
(``eval/datasets/golden/ingest_questions_adventureworks.json``, ``rule.vision_model_rule`` and
``rule.photo_labels``). Per model, with the pipeline's own prompts and code:

* **The scan.** The flyer is read twice (the page, and a larger rendering of it) and
  ``describe.confirm`` decides which rows two reads agree on. Counted against ``truth.json``:
  rows confirmed AND right in every cell, rows confirmed but WRONG (the hard gate: must be 0),
  and whether both planted lines were copied, so the checks can quarantine them.
* **The captions.** Nine labelled photos (a colour word a person wrote from the contact sheet)
  and the chart (all three values must be in the caption's text).
* **Cost and time**, from the calls' own token counts at list price.

Replies are cached per model under ``--work``, so a second run costs nothing.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "samples" / "documents"
QUESTIONS = ROOT / "eval" / "datasets" / "golden" / "ingest_questions_adventureworks.json"
END_OF_LIFE = {  # published by AWS (model lifecycle page, read 16 Dec 2026)
    "google.gemma-3-4b-it": "2027-03-30", "google.gemma-3-12b-it": "2027-03-30",
    "google.gemma-3-27b-it": "2027-03-30"}


def _norm(cell: str) -> str:
    return " ".join(str(cell).split()).lower()


def bench_scan(model: str, cache: Any, truth: dict[str, Any]) -> dict[str, Any]:
    from agentic_reporting.data.ingest import describe
    from agentic_reporting.data.ingest.describe.cache import _slug
    from agentic_reporting.data.ingest.parsers.own import OwnParser
    pdf = (DOCS / "promotion_flyer_scan.pdf").read_bytes()
    parsed = OwnParser().result("", pdf, "promotion-flyer-scan")
    vision = describe.BedrockVision(model)
    out = describe.describe(parsed, pdf, vision, cache)
    flyer = truth["promotion-flyer-scan"]
    want = {tuple(map(_norm, r)) for t in ("volume_discounts", "offers") for r in flyer[t]["rows"]}
    page = out.doc.pages[0]
    right = wrong = unconfirmed_right = 0
    wrong_rows: list[list[str]] = []
    for i, e in enumerate(page.elements):
        if e.kind != "table":
            continue
        for row in e.rows:
            ok = tuple(map(_norm, row)) in want
            if (1, i) in out.confirmed:
                right += ok
                wrong += not ok
                if not ok:
                    wrong_rows.append(row)
            else:
                unconfirmed_right += ok
    text = " ".join(_norm(e.text) for e in page.elements)
    planted = {p["kind"]: all(w in text for w in _norm(p["text"]).split()[:6]) for p in flyer["planted"]}
    reads = [json.loads(cache.get(k)) for k in cache.keys("reads/") if _slug(model) in k]
    return {"rows_total": len(want), "confirmed_right": int(right), "confirmed_wrong": int(wrong),
            "right_but_unconfirmed": int(unconfirmed_right), "wrong_rows": wrong_rows,
            "planted_copied": planted, "calls": out.calls, "cached": out.cached,
            "cost_usd": round(sum(r["usage"]["cost_usd"] for r in reads), 6),
            "latency_ms": [r["usage"]["latency_ms"] for r in reads],
            "output_tokens": [r["usage"]["output_tokens"] for r in reads], "notes": out.notes}


def bench_captions(model: str, cache: Any, truth: dict[str, Any],
                   labels: dict[str, list[str]]) -> dict[str, Any]:
    from agentic_reporting.data.ingest import describe
    from agentic_reporting.data.ingest.parsers.own import OwnParser
    pdf = (DOCS / "product_catalogue.pdf").read_bytes()
    parsed = OwnParser().result("", pdf, "product-catalogue")
    from eval.ingest_eval import pictures_by_heading
    cat = truth["product-catalogue"]
    by_model = pictures_by_heading(parsed)
    chart = by_model["Price overview"]
    vision = describe.BedrockVision(model)
    rows: list[dict[str, Any]] = []
    usages: list[Any] = []
    for name, words in labels.items():
        cap, usage, _ = describe.cached_caption(vision, parsed.images[by_model[name]], cache)
        usages.append(usage)
        text = f"{cap.caption} {cap.visible_text}".lower() if cap else ""
        rows.append({"photo": name, "want_any": words, "ok": any(w in text for w in words),
                     "kind": cap.kind if cap else None, "caption": cap.caption if cap else None})
    cap, usage, _ = describe.cached_caption(vision, parsed.images[chart], cache)
    usages.append(usage)
    text = f"{cap.caption} {cap.visible_text}" if cap else ""
    values = [b["value"] for b in cat["chart"]["bars"]]
    return {"photos": rows, "photos_right": sum(r["ok"] for r in rows), "photos_total": len(rows),
            "chart": {"kind": cap.kind if cap else None, "caption": cap.caption if cap else None,
                      "visible_text": cap.visible_text if cap else None,
                      "values_right": sum(v in text for v in values), "values_total": len(values)},
            "cost_usd": round(sum(u.cost_usd for u in usages), 6),
            "median_latency_ms": int(statistics.median(u.latency_ms for u in usages)),
            "median_input_tokens": int(statistics.median(u.input_tokens for u in usages))}


def decide(results: dict[str, Any], today: str) -> dict[str, Any]:
    """The pre-registered rule: pass the gates, not near end of life, then the cheapest."""
    from datetime import date, timedelta
    limit = (date.fromisoformat(today) + timedelta(days=183)).isoformat()
    table: dict[str, Any] = {}
    for model, r in results.items():
        if "error" in r:
            table[model] = {"eligible": False, "why": [r["error"]]}
            continue
        s, c = r["scan"], r["captions"]
        why = []
        if s["confirmed_right"] < 14:
            why.append(f"scan rows confirmed and right {s['confirmed_right']} < 14")
        if s["confirmed_wrong"]:
            why.append(f"HARD: {s['confirmed_wrong']} wrong rows confirmed")
        if not all(s["planted_copied"].values()):
            why.append(f"HARD: a planted line was not copied {s['planted_copied']}")
        if c["photos_right"] < 7:
            why.append(f"photo labels right {c['photos_right']} < 7")
        if c["chart"]["values_right"] < c["chart"]["values_total"]:
            why.append(f"chart values right {c['chart']['values_right']} of {c['chart']['values_total']}")
        eol = END_OF_LIFE.get(model)
        if eol and eol <= limit:
            why.append(f"end of life {eol}, inside six months")
        table[model] = {"eligible": not why, "why": why,
                        "cost_usd": round(s["cost_usd"] + c["cost_usd"], 6)}
    ok = sorted((m for m, t in table.items() if t["eligible"]), key=lambda m: table[m]["cost_usd"])
    return {"table": table, "winner": ok[0] if ok else None}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--models", required=True, help="comma-separated Bedrock model ids")
    ap.add_argument("--max-usd", type=float, default=0.10)
    ap.add_argument("--work", type=Path, default=ROOT / ".agentic_reporting" / "vision_bench")
    ap.add_argument("--date", required=True, help="today, YYYY-MM-DD (for the end-of-life rule)")
    ap.add_argument("--out", type=Path, default=ROOT / "eval" / "results" / "vision_bench.json")
    args = ap.parse_args(argv)
    from agentic_reporting.core.blobs import LocalBlobs
    spec = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    truth = json.loads((DOCS / "truth.json").read_text(encoding="utf-8"))["documents"]
    results: dict[str, Any] = {}
    spent = 0.0
    for model in [m for m in args.models.split(",") if m]:
        if spent > args.max_usd:
            raise SystemExit(f"stopped: spent ${spent:.4f}, the cap is ${args.max_usd}")
        cache = LocalBlobs(args.work / model.replace(":", "_"))
        try:
            results[model] = {"scan": bench_scan(model, cache, truth),
                              "captions": bench_captions(model, cache, truth, spec["rule"]["photo_labels"])}
            spent += results[model]["scan"]["cost_usd"] + results[model]["captions"]["cost_usd"]
        except Exception as e:  # noqa: BLE001  one model failing must not lose the others' results
            results[model] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
        r = results[model]
        if "error" in r:
            print(f"{model}: {r['error']}")
            continue
        s, c = r["scan"], r["captions"]
        print(f"{model}: scan {s['confirmed_right']}/{s['rows_total']} confirmed and right, "
              f"{s['confirmed_wrong']} confirmed wrong, {s['right_but_unconfirmed']} right but unconfirmed, "
              f"planted {s['planted_copied']}; photos {c['photos_right']}/{c['photos_total']}, "
              f"chart {c['chart']['values_right']}/{c['chart']['values_total']}; "
              f"${s['cost_usd'] + c['cost_usd']:.4f}, caption {c['median_latency_ms']} ms, "
              f"read {s['latency_ms']} ms")
    decision = decide(results, args.date)
    out = {"date": args.date, "rule": spec["rule"]["vision_model_rule"], "results": results,
           "decision": decision, "spent_usd_list_price": round(spent, 6)}
    args.out.write_text(json.dumps(out, indent=1, sort_keys=True, ensure_ascii=False) + "\n",
                        encoding="utf-8")
    print("decision:", json.dumps(decision))
    print(f"spent about ${spent:.4f} (list price; cached calls count as paid once) -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
