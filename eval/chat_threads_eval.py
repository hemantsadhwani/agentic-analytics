"""Conversations with the chatbot (ADR-0021, ADR-0022): follow-ups, saved terms, default scope.

    python -m eval.chat_threads_eval                # offline (--fake is the default), $0
    python -m eval.chat_threads_eval --provider bedrock-converse --model google.gemma-3-12b-it

Golden file: ``eval/datasets/golden_threads/chat_threads_adventureworks.json`` (its own
folder: the report eval reads every file in ``golden/``). Each conversation is one thread of
one user. Per turn it scores:

* **standalone**: the question the code really asked equals the expected one (this is the
  rewrite: follow-up, saved term, default scope, option pick);
* **status**: answered / clarify / refused as expected;
* **numbers** (answered): the rows hold the expected numbers. SQL turns: the result of the
  hand-written reference SQL of the standalone question; forecast turns: the fixture store.

The eval first re-runs every reference SQL and fails if it no longer gives ``expected``.

Negative controls, which must fail if the code is broken on purpose:

* ``no-carry-over``: follow-up rewriting switched off. Every follow-up turn must then NOT be
  answered with the expected numbers;
* ``owners-swapped``: a saved term or a default scope set by one user, the question asked by
  the other. It must not be rewritten, and must not be answered with the expected numbers.

``--fake`` (the default) answers with the reference SQL (``FakeSQLProvider``) and template
prose: it proves the rewriting and the plumbing, not a model. ``--provider`` runs a real
model (costs cents; not run for this file yet). Exit 1 on any miss in fake mode.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any
from unittest import mock

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from eval.chat_eval import rows_match

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "eval" / "datasets" / "golden_threads" / "chat_threads_adventureworks.json"
DB = ROOT / "samples" / "adventureworks.sqlite"
FOLLOW_UP_RULES = {"slot", "metric"}       # turns that depend on carrying the last one over


def make_deps(sql_p: Any, ans_p: Any, store_path: str) -> Any:
    from agentic_reporting.forecast_chat import Forecasts
    from agentic_reporting.providers.fake import FakeToolPicker
    from agentic_reporting.ratelimit import MemoryRateLimiter
    from agentic_reporting.session import Deps, Limits
    from agentic_reporting.store.memory import MemoryStore
    picker = FakeToolPicker() if getattr(sql_p, "name", "") == "fake" else sql_p
    return Deps(DB, sql_p, ans_p, MemoryStore(), MemoryRateLimiter(),
                forecasts=Forecasts(store_path, picker), limits=Limits(1000, 10000, 100.0))


def run_conversation(conv: dict[str, Any], deps: Any, user: str | None = None) -> list[Any]:
    from agentic_reporting.identity import User
    from agentic_reporting.session import ask_as
    who, thread, out = User(user or conv["user"]), None, []
    for t in conv["turns"]:
        turn = ask_as(who, t["message"], deps, thread=thread)
        thread = turn.thread or thread
        out.append(turn)
    return out


def score(t: dict[str, Any], turn: Any) -> list[str]:
    why = []
    if turn.standalone != t["standalone"]:
        why.append(f"standalone {turn.standalone!r} != {t['standalone']!r}")
    if turn.status != t["status"]:
        why.append(f"status {turn.status} != {t['status']}: {turn.answer.text[:120]}")
    if t["status"] == "answered" and "expected" in t and not rows_match(turn.answer.rows,
                                                                         t["expected"]):
        why.append(f"rows {turn.answer.rows[:3]} != {t['expected'][:3]}")
    if t.get("metric") and (turn.answer.metric or {}).get("name") not in (None, t["metric"]):
        why.append(f"metric {(turn.answer.metric or {}).get('name')} != {t['metric']}")
    return why


def same_answer(t: dict[str, Any], turn: Any) -> bool:
    """True if the turn was answered with the expected numbers (a control must not be)."""
    return (turn.status == "answered" and "expected" in t
            and rows_match(turn.answer.rows, t["expected"]))


def controls(convs: list[dict[str, Any]], new_deps: Any) -> tuple[list[str], list[str]]:
    from agentic_reporting import followup
    fails, lines = [], []
    # 1. carry-over switched off: follow-up turns must not get the expected answer
    checked = leaked = 0
    with mock.patch.object(followup, "rewrite",
                           lambda message, last, g, idx: followup.FollowUp(message)):
        for c in convs:
            turns = run_conversation(c, new_deps())
            for t, turn in zip(c["turns"], turns, strict=True):
                if t.get("rule") in FOLLOW_UP_RULES:
                    checked += 1
                    leaked += same_answer(t, turn)
    lines.append(f"control/no-carry-over   {checked - leaked}/{checked} follow-up turns lost "
                 "their answer when carry-over is off")
    if leaked or not checked:
        fails.append(f"control/no-carry-over: {leaked} follow-up turns answered without it")
    # 2. owners swapped: the setup turn by one user, the question by the other
    checked = leaked = 0
    for c in convs:
        for i, t in enumerate(c["turns"]):
            if t.get("rule") not in ("term", "default"):
                continue
            deps = new_deps()
            other = "ravi" if c["user"] == "asha" else "asha"
            run_conversation({"turns": c["turns"][:i]}, deps, c["user"])
            turn = run_conversation({"turns": [t]}, deps, other)[0]
            checked += 1
            leaked += same_answer(t, turn) or turn.standalone == t["standalone"]
    lines.append(f"control/owners-swapped  {checked - leaked}/{checked} saved terms or defaults "
                 "did not apply for the other user")
    if leaked or not checked:
        fails.append(f"control/owners-swapped: {leaked} leaked across users")
    return fails, lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fake", action="store_true", default=True,
                    help="offline: reference SQL + template prose (the default)")
    ap.add_argument("--provider", help="a real provider instead of the fake (costs money)")
    ap.add_argument("--model", help="LLM_MODEL for the provider")
    args = ap.parse_args(argv)
    if not DB.is_file():
        print(f"CHAT-THREADS-EVAL FAIL: {DB} is missing; run python samples/load_adventureworks.py")
        return 1
    from agentic_reporting.data import run_query
    from agentic_reporting.providers.fake import (
        FactsFakeProvider,
        FakeSQLProvider,
        question_key,
    )
    from forecasting.fixture_store import build_store
    convs = json.loads(GOLDEN.read_text(encoding="utf-8"))["conversations"]
    failures: list[str] = []
    for c in convs:
        for t in c["turns"]:
            if "reference_sql" in t:
                got = run_query(DB, t["reference_sql"]).rows
                first = [[row[0]] for row in t["expected"]]      # comparisons list two values
                if not rows_match(got, first):
                    failures.append(f"reference SQL drifted for {t['standalone']!r}: {got}")
    known = {question_key(t["standalone"]): (t["reference_sql"], [t["metric"]])
             for c in convs for t in c["turns"] if "reference_sql" in t}
    fake = not args.provider
    if fake:
        def providers() -> tuple[Any, Any]:
            return FakeSQLProvider(extra=known), FactsFakeProvider()
        label = "fake/reference-sql"
    else:
        import os
        if args.model:
            os.environ["LLM_MODEL"] = args.model
        from agentic_reporting.providers.router import get_provider
        p = get_provider(args.provider)

        def providers() -> tuple[Any, Any]:
            return p, p
        label = f"{args.provider}/{getattr(p, 'model', '?')}"
    with tempfile.TemporaryDirectory() as tmp:
        store_path = str(build_store(Path(tmp) / "fixture_store.sqlite"))

        def new_deps() -> Any:
            return make_deps(*providers(), store_path)
        n = ok = 0
        for c in convs:
            print(f"  {c['id']} ({c['user']}): {', '.join(c['covers'])}")
            for t, turn in zip(c["turns"], run_conversation(c, new_deps()), strict=True):
                why = score(t, turn)
                n += 1
                ok += not why
                print(f"    {'ok  ' if not why else 'FAIL'} {turn.status:<10} {t['message'][:34]!r:<38}"
                      f" -> {turn.standalone[:70]!r}")
                if why:
                    print(f"         {'; '.join(why)[:300]}")
                    failures.append(f"{c['id']}: {t['message']!r}: {'; '.join(why)}")
        print(f"{label}: {ok}/{n} turns as expected over {len(convs)} conversations")
        cfails, clines = controls(convs, new_deps)
    for line in clines:
        print(f"  {'ok  ' if not cfails else '    '} {line}")
    failures += cfails
    for f in failures:
        print(f"  - {f}")
    if failures and fake:
        print(f"CHAT-THREADS-EVAL FAIL ({len(failures)})")
        return 1
    print("CHAT-THREADS-EVAL " + ("PASS" if not failures else
                                  "DONE (real model: misses are measurements)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
