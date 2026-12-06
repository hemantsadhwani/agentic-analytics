"""Forecast questions in the chatbot (ADR-0018): golden questions and negative controls.

    python -m eval.forecast_chat_eval            # offline, $0, exit 1 on any failure

Names resolve against ``samples/adventureworks.sqlite``; the numbers come from the fixture
forecast store (``forecasting/fixture_store.build_store``), written to a temporary folder,
so the eval is hermetic. Golden file: ``eval/datasets/golden/chat_forecast_questions.json``.

Per question it scores:

* **behaviour**: the expected status (answered / refused / not_understood / unavailable), the
  expected words in the text, and, for an ask-back, the expected rephrased options. Every
  rephrased option must itself be an answered golden question (the round trip);
* **tool**: the tool name and the exact arguments the checked pick sent over MCP;
* **numbers** (answered): the rows equal the hand-typed fixture rows, and every number in
  the answer text is one of those rows' cells (scanned again here, not taken from the bot).

Negative controls: four faulty pickers (drops a value, invents a value, names an unknown
tool, sets ``as_of``) must end refused in every answered case where they changed the pick,
and a fabricating answer writer must never get its number into the answer text.

The picker is ``FakeToolPicker`` (a word table): this proves the route and its checks, not
a model's choice of tool.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "eval" / "datasets" / "golden" / "chat_forecast_questions.json"
DB = ROOT / "samples" / "adventureworks.sqlite"


def run_one(q: dict[str, Any], store: str, picker: Any = None, writer: Any = None) -> Any:
    from agentic_reporting.chat import ask
    from agentic_reporting.forecast_chat import Forecasts
    from agentic_reporting.providers.fake import FactsFakeProvider, FakeToolPicker
    fc = None if "store" in q and q["store"] is None else Forecasts(store, picker or FakeToolPicker())
    return ask(q["question"], DB, None, writer or FactsFakeProvider(), forecasts=fc)


def numbers_ok(text: str, tool: str, rows: list[list[Any]]) -> list[str]:
    """Numbers in ``text`` that are not a cell of ``rows``. Dates, text cells and the tool's
    column names (``coverage_80_pct``) are names, not claims; they come from the contract."""
    from agentic_reporting.check import scan
    from agentic_reporting.data import table_result
    from forecasting.contracts import COLUMNS
    t = table_result(COLUMNS[tool], rows)
    names = [v for r in rows for v in r if isinstance(v, str)]
    names += [form for c in COLUMNS[tool] for form in (c, c.replace("_", " "))]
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
        elif bad := numbers_ok(a.text, q["expected_tool"], q["expected_rows"]):
            why.append(f"numbers not in the fixture rows: {bad}")
    return why


def controls(golden: list[dict[str, Any]], store: str) -> tuple[list[str], list[str]]:
    from agentic_reporting.providers import fake
    fails, lines = [], []
    answered = [q for q in golden if q["expected_status"] == "answered"]
    for picker in (fake.DropsValuePicker(), fake.InventsValuePicker(), fake.UnknownToolPicker(),
                   fake.SetsAsOfPicker()):
        runs = [(q, run_one(q, store, picker=picker)) for q in answered]
        changed = [a for q, a in runs if (a.tool or {}).get("name") != q["expected_tool"]
                   or a.tool.get("arguments") != q["expected_arguments"]]
        refused = sum(a.status == "refused" and a.forecast_meta is None for a in changed)
        lines.append(f"control/{picker.model:<22} {refused}/{len(changed)} changed picks refused "
                     f"before any tool call ({len(answered) - len(changed)} left nothing to change)")
        if refused != len(changed) or not changed:
            fails.append(f"control/{picker.model}: a faulty pick was called")
    runs = [run_one(q, store, writer=fake.FabricatingProvider()) for q in answered]
    leaked = [a.question for a in runs if fake.FABRICATED in a.text]
    model_runs = sum(a.check is not None for a in runs)
    lines.append(f"control/fabricating-writer    0 of {len(runs)} answers may carry the made-up "
                 f"number: {len(leaked)} did ({model_runs} went to the model writer)")
    if leaked or not model_runs:
        fails.append(f"control/fabricating-writer: leaked into {leaked}")
    return fails, lines


def main(argv: list[str] | None = None) -> int:
    from forecasting.fixture_store import build_store
    if not DB.is_file():
        print(f"FORECAST-CHAT-EVAL FAIL: {DB} is missing; run python samples/load_adventureworks.py")
        return 1
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))["questions"]
    answered = {q["question"] for q in golden if q["expected_status"] == "answered"}
    failures = [f"option {o!r} is not an answered golden question" for q in golden
                for o in q.get("expected_options", []) if o not in answered]
    passed = 0
    with tempfile.TemporaryDirectory() as tmp:
        store = str(build_store(Path(tmp) / "fixture_store.sqlite"))
        for q in golden:
            a = run_one(q, store)
            why = score(q, a)
            tool = f"{a.tool['name']}{' (repaired)' if a.tool['repaired'] else ''}" if a.tool else "-"
            print(f"  {'ok  ' if not why else 'FAIL'} {a.status:<14} {tool:<28} {q['question'][:60]}")
            passed += not why
            if why:
                print(f"         {'; '.join(why)[:300]}")
                failures.append(f"{q['question']}: {'; '.join(why)}")
        print(f"golden: {passed}/{len(golden)} questions as expected")
        cfails, clines = controls(golden, store)
    for line in clines:
        print(f"  {'ok  ' if not cfails else '    '} {line}")
    failures += cfails
    for f in failures:
        print(f"  - {f}")
    print(f"FORECAST-CHAT-EVAL {'FAIL (' + str(len(failures)) + ')' if failures else 'PASS'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
