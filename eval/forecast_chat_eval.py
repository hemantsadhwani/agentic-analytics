"""Forecast questions in the chatbot (ADR-0018): golden questions and negative controls.

    python -m eval.forecast_chat_eval            # offline, $0, exit 1 on any failure
    python -m eval.forecast_chat_eval --provider bedrock-converse --model google.gemma-3-12b-it \\
        --out eval/results/forecast_chat_gemma-3-12b_<date>.json
                                                 # a real model picks the tool and writes the
                                                 # prose; misses are measurements, exit 0

Names resolve against ``samples/adventureworks.sqlite``; the numbers come from the fixture
forecast store (``eval/fixture_store.build_store``), written to a temporary folder,
so the eval is hermetic. Golden file: ``eval/datasets/golden/chat_forecast_questions.json``.

Per question it scores:

* **behaviour**: the expected status (answered / refused / not_understood / unavailable), the
  expected words in the text, and, for an ask-back, the expected rephrased options. Every
  rephrased option must itself be an answered golden question (the round trip);
* **tool**: the tool name and the exact arguments the checked pick sent over MCP;
* **numbers** (answered): the rows equal the hand-typed fixture rows, and every number in
  the answer text is one of those rows' cells (scanned again here, not taken from the bot).

Negative controls: four faulty pickers (drops a value, invents a value, names an unknown
tool, sets ``as_of``) must end refused in every answered case where they changed the pick.
Every known tool's answer sentence is written by code (8 Dec 2026), so a fabricating answer
writer must never be asked, and its number never reaches the answer text. A guess in
an argument code never resolved (``as_of``, a category for a total question) is dropped
before the check (8 Dec 2026, ADR-0018): those runs must be called with exactly the golden
arguments and give the golden answer.

The default picker is ``FakeToolPicker`` (a word table): this proves the route and its
checks, not a model's choice of tool. ``--provider`` (not ``fake``) puts a real model in both
seats, the tool picker and the answer writer, over the same fixture store; the controls stay
offline.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

from eval import recorded

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "eval" / "datasets" / "golden" / "chat_forecast_questions.json"
DB = ROOT / "samples" / "adventureworks.sqlite"


def run_one(q: dict[str, Any], store: str, picker: Any = None, writer: Any = None) -> Any:
    from agentic_reporting.agents.sales_chat.chat import AskOptions, ask
    from agentic_reporting.agents.sales_chat.forecast_chat import Forecasts
    from agentic_reporting.core.providers.fake import FactsFakeProvider, FakeToolPicker
    fc = None if "store" in q and q["store"] is None else Forecasts(store, picker or FakeToolPicker())
    return ask(q["question"], DB, None, writer or FactsFakeProvider(), options=AskOptions(forecasts=fc))


def record(q: dict[str, Any], a: Any, why: list[str]) -> dict[str, Any]:
    """One question's result for ``--out``: what was offered, picked, dropped, sent, answered."""
    t = a.tool or {}
    return {"question": q["question"], "expected_status": q["expected_status"],
            "status": a.status, "ok": not why, "why": why, "tool": t.get("name"),
            "arguments": t.get("arguments"), "dropped": t.get("dropped") or {},
            "offered": t.get("offered"), "repaired": t.get("repaired"),
            "problems": t.get("problems") or [],
            "path": t.get("path"), "model": a.model, "rows": len(a.rows),
            "answer_mode": a.answer_mode, "text": a.text, "cost_usd": round(a.cost_usd, 6)}


def real_provider(name: str, model: str | None) -> Any:
    from agentic_reporting.core.providers.router import get_provider
    return recorded.wrap(get_provider(name, model))


def numbers_ok(text: str, tool: str, rows: list[list[Any]],
               arguments: dict[str, Any] | None = None) -> list[str]:
    """Numbers in ``text`` that are not a cell of ``rows``. Dates, text cells, the tool's
    column names (``coverage_80_pct``) and the text values of the arguments sent (code's
    resolved values, e.g. the month ``2013-12`` explained) are names, not claims."""
    from agentic_reporting.core.check import scan
    from agentic_reporting.data.query import table_result
    from forecasting.contracts import COLUMNS
    t = table_result(COLUMNS[tool], rows)
    names = [v for r in rows for v in r if isinstance(v, str)]
    names += [form for c in COLUMNS[tool] for form in (c, c.replace("_", " "))]
    names += [v for v in (arguments or {}).values() if isinstance(v, str)]
    return [h.token for h in scan(text, t.facts, t.dates_ok, names=names) if h.fact_key is None]


def score(q: dict[str, Any], a: Any) -> list[str]:
    """Every way the answer differs from the golden one (empty = pass)."""
    why = []
    if a.status != q["expected_status"]:
        why.append(f"status {a.status} != {q['expected_status']}")
    if q.get("expected_text") and q["expected_text"] not in a.text:
        why.append(f"text lacks {q['expected_text']!r}")
    if "expected_options" in q and sorted(o.get("rephrase") for o in a.options) != sorted(
            q["expected_options"]):
        why.append(f"options {[o.get('rephrase') for o in a.options]}")
    if "expected_tool" in q:
        got = (a.tool or {}).get("name"), (a.tool or {}).get("arguments")
        if got != (q["expected_tool"], q["expected_arguments"]):
            why.append(f"tool {got}")
    if q["expected_status"] == "answered":
        if a.rows != q["expected_rows"]:
            why.append(f"rows {a.rows}")
        elif bad := numbers_ok(a.text, q["expected_tool"], q["expected_rows"],
                               (a.tool or {}).get("arguments")):
            why.append(f"numbers not in the fixture rows: {bad}")
    return why


def controls(golden: list[dict[str, Any]], store: str) -> tuple[list[str], list[str]]:
    from agentic_reporting.core.providers import fake
    fails, lines = [], []
    answered = [q for q in golden if q["expected_status"] == "answered"]
    for picker in (fake.DropsValuePicker(), fake.InventsValuePicker(), fake.UnknownToolPicker(),
                   fake.SetsAsOfPicker()):
        runs = [(q, run_one(q, store, picker=picker)) for q in answered]
        changed = [a for q, a in runs if (a.tool or {}).get("name") != q["expected_tool"]
                   or a.tool.get("arguments") != q["expected_arguments"]]
        refused = sum(a.status == "refused" and a.forecast_meta is None for a in changed)
        # A guess in an argument code never resolved is dropped before the check (8 Dec 2026):
        # the call then carries exactly the golden arguments and must give the golden answer.
        dropped = [(q, a) for q, a in runs
                   if all(a is not c for c in changed) and (a.tool or {}).get("dropped")]
        exact = sum(not score(q, a) for q, a in dropped)
        lines.append(f"control/{picker.model:<22} {refused}/{len(changed)} changed picks refused "
                     f"before any tool call; {exact}/{len(dropped)} guesses dropped, called as "
                     f"asked ({len(answered) - len(changed) - len(dropped)} left nothing to change)")
        if refused != len(changed) or exact != len(dropped) or not (changed or dropped):
            fails.append(f"control/{picker.model}: a faulty pick was called")
    # Since 8 Dec 2026 code writes the sentence for every known tool's table, so the writer
    # must not even be asked; the model-writer path (a tool the chat has not seen) and its
    # checker are proven in tests/agents/sales_chat/test_forecast_chat.py with the same fabricating writer.
    writers = [fake.FabricatingProvider() for _ in answered]
    runs = [run_one(q, store, writer=w) for q, w in zip(answered, writers, strict=True)]
    leaked = [a.question for a in runs if fake.FABRICATED in a.text]
    asked = sum(bool(w.calls) for w in writers)
    lines.append(f"control/fabricating-writer    0 of {len(runs)} answers may carry the made-up "
                 f"number: {len(leaked)} did ({asked} asked the writer; code writes known tables)")
    if leaked or asked:
        fails.append(f"control/fabricating-writer: leaked into {leaked}, writer asked {asked}x")
    return fails, lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--provider", default="fake",
                    help="fake (offline, the gate) or a real provider, e.g. bedrock-converse")
    ap.add_argument("--model", help="the provider's model, e.g. google.gemma-3-12b-it")
    ap.add_argument("--out", help="write every question's result as JSON (eval/results/)")
    args = ap.parse_args(argv)
    from eval.fixture_store import build_store
    real = real_provider(args.provider, args.model) if args.provider != "fake" else None
    label = f"{args.provider}/{real.model}" if real else "fake/tool-picker-fake-1"
    if not DB.is_file():
        print(f"FORECAST-CHAT-EVAL FAIL: {DB} is missing; run python samples/load_adventureworks.py")
        return 1
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))["questions"]
    answered = {q["question"] for q in golden if q["expected_status"] == "answered"}
    failures = [f"option {o!r} is not an answered golden question" for q in golden
                for o in q.get("expected_options", []) if o not in answered]
    passed, records = 0, []
    with tempfile.TemporaryDirectory() as tmp:
        store = str(build_store(Path(tmp) / "fixture_store.sqlite"))
        cost = 0.0
        for q in golden:
            a = run_one(q, store, picker=real, writer=real)
            cost += a.cost_usd
            why = score(q, a)
            tool = f"{a.tool['name']}{' (repaired)' if a.tool['repaired'] else ''}" if a.tool else "-"
            print(f"  {'ok  ' if not why else 'FAIL'} {a.status:<14} {tool:<28} {q['question'][:60]}")
            passed += not why
            records.append(record(q, a, why))
            if a.tool and a.tool.get("dropped"):
                print(f"         dropped (not asked): {json.dumps(a.tool['dropped'], sort_keys=True)}")
            if why:
                print(f"         {'; '.join(why)[:300]}")
                if real:
                    print(f"         text: {a.text[:300]}")
                failures.append(f"{q['question']}: {'; '.join(why)}")
        print(f"golden ({label}): {passed}/{len(golden)} questions as expected · ${cost:.5f}")
        cfails, clines = controls(golden, store)
    for line in clines:
        print(f"  {'ok  ' if not cfails else '    '} {line}")
    failures += cfails
    if args.out:
        out = {"provider": args.provider, "model": real.model if real else label.split("/")[1],
               "date": date.today().isoformat(), "golden": GOLDEN.relative_to(ROOT).as_posix(),
               "store": "eval/fixture_store.py (hermetic fixture)", "passed": passed,
               "total": len(golden), "cost_usd": round(cost, 6), "questions": records,
               "controls": {"ok": not cfails, "lines": clines}}
        Path(args.out).write_text(json.dumps(out, indent=1, default=str) + "\n", encoding="utf-8")
        print(f"wrote {args.out}")
    for f in failures:
        print(f"  - {f}")
    if real and not cfails:
        print("FORECAST-CHAT-EVAL " + ("PASS" if not failures else
                                       "DONE (real model: golden misses are measurements)"))
        return 0
    print(f"FORECAST-CHAT-EVAL {'FAIL (' + str(len(failures)) + ')' if failures else 'PASS'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(recorded.run(main))
