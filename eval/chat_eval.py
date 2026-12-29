"""Chatbot eval over AdventureWorks: understanding, SQL execution accuracy, checked answers.

    python -m eval.chat_eval --fake                                   # offline gate, $0
    python -m eval.chat_eval --provider bedrock-converse --model google.gemma-3-12b-it \\
        --repeats 3 --out eval/results/chat_bench_<date>.json          # real calls, costs cents

Golden file: ``eval/datasets/golden/chat_questions_adventureworks.json`` (regenerate with
``python -m eval.datasets.golden.make_chat_golden``). The eval first re-runs every
``reference_sql`` and fails if it no longer gives ``expected``. Per question it scores:

* **behaviour**: the status is the expected one (answered / clarify / not_understood /
  refused); a clarify offers the expected metrics;
* **understanding** (answered only, no LLM involved): the governed metric, the linked tables,
  the resolved value filters and the resolved date range are exactly the expected ones;
* **execution accuracy**: the model's SQL returns the expected rows: same row count, and every
  expected cell is in its row (text equal, numbers within 0.5%); extra columns are allowed;
* **answer check**: a model-written answer passed the deterministic number checker (a
  one-row result is answered by template and has nothing to check).

**Two-period questions** (ADR-0015) carry ``reference_sql_earlier`` too: hand-written SQL for
the second period. The expected table is built HERE from the two hand-written results (label,
value, earlier value, change), not by ``agentic_reporting.agents.sales_chat.compare``; understanding also
checks the comparison rule and the second range. A clarify option may be a rephrased
question instead of a metric; every such rephrasing must itself be an answered golden
question, so the ask-back round trip is scored end to end.

Negative controls (offline, every run) prove the gates can fail:

* ``unsafe``: every SQL answer is an ``UPDATE``: all must be refused before execution;
* ``drops-filter``: the right SQL with every value filter and date removed: every question
  that has a filter or a date must be refused (the missing-literal check, after its repair);
* ``no-rows``: the right SQL returning no rows: execution accuracy must be zero.

``--fake`` writes the golden reference SQL (``FakeSQLProvider``) and template prose
(``FactsFakeProvider``): it proves understanding, the guards and the comparison, not a model's
SQL. A real provider measures the model. Exit 1 on any failure in ``--fake`` mode.

**The question reader** (ADR-0032; phase 1 of its build):

    python -m eval.chat_eval --fake --golden eval/datasets/golden/chat_plain_dev_adventureworks.json \
        --reader fake                    # the set's own reference requests: checks + compiler
    python -m eval.chat_eval --golden <plain set> --reader <custom-model-deployment ARN>
    python -m eval.chat_eval --golden <plain set> --url https://d1u48d0s5pms0q.cloudfront.net

``--golden PATH`` scores another file of the same shape (the plain-words sets add a reference
``request`` per question). ``--reader`` is ``off`` (default), ``fake`` (reads each question as
the file's reference request says: proves the checks and the compiler, not a model), or a
Bedrock model id / custom-model deployment ARN (``--reader-url`` for an OpenAI-compatible
server). ``--url`` asks a deployed API (``POST /api/ask``) instead of running in process: the
same scoring, through the real stack, with whatever reader that deployment has.

Reader metrics: **exact reading** (the reader's request equals the reference request),
**answered by the reader** (its reading passed every check and was answered), **wrong
answers** (answered, rows not the expected ones: the number that must stay near zero),
**refusals correct** (a question the set expects not to be answered was not answered),
**invalid output**, the reader's p50/p95 latency and mean input tokens. Only the default
golden file is a CI gate; any other file is a measurement.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "eval" / "datasets" / "golden" / "chat_questions_adventureworks.json"
DB = ROOT / "samples" / "adventureworks.sqlite"
TOLERANCE = 0.005


def _cell_eq(a: Any, e: Any) -> bool:
    if isinstance(e, (int, float)) and not isinstance(e, bool):
        return (isinstance(a, (int, float)) and not isinstance(a, bool)
                and math.isclose(float(a), float(e), rel_tol=TOLERANCE, abs_tol=1e-9))
    return a == e


def rows_match(actual: list[list[Any]], expected: list[list[Any]]) -> bool:
    """Same row count; each expected row's cells all appear in a distinct actual row."""
    def empty(rows: list[list[Any]]) -> bool:
        return not rows or all(all(v is None for v in r) for r in rows)
    if empty(expected) or empty(actual):
        return empty(expected) and empty(actual)
    if len(actual) != len(expected):
        return False
    free = list(range(len(actual)))
    for e_row in expected:
        hit = next((i for i in free if all(any(_cell_eq(a, e) for a in actual[i])
                                           for e in e_row)), None)
        if hit is None:
            return False
        free.remove(hit)
    return True


def _units() -> dict[str, str | None]:
    from agentic_reporting.data.schema_graph import load_metrics
    return {m.name: m.unit for m in load_metrics()}


def expected_rows(q: dict[str, Any]) -> list[list[Any]]:
    """What the bot must return. For two periods: built from the two reference results."""
    if "expected_earlier" not in q:
        return q["expected"]
    def split(row: list[Any]) -> tuple[tuple[Any, ...], Any]:
        return tuple(v for v in row if isinstance(v, str)), row[-1]     # metric is last
    earlier = dict(split(r) for r in q["expected_earlier"])
    changes = q["expected_compare"]["relation"] in ("year_earlier", "previous_period")
    pct = _units().get(q["expected_metric"]) == "pct"
    out = []
    for row in q["expected"]:
        key, now = split(row)
        before = earlier.get(key)
        r = [*key, now, before]
        if changes and before is not None:
            r += [round(now - before, 1)] if pct else [round(now - before, 2)] + (
                [round(100.0 * (now - before) / abs(before), 1)] if before else [])
        out.append(r)
    return out


def understood(a: Any, q: dict[str, Any]) -> tuple[bool, list[str]]:
    why = []
    if not a.metric or a.metric["name"] != q["expected_metric"]:
        why.append(f"metric {(a.metric or {}).get('name')} != {q['expected_metric']}")
    if set(a.tables) != set(q["expected_tables"]):
        why.append(f"tables {sorted(a.tables)} != {sorted(q['expected_tables'])}")
    got = {f["column"]: sorted(f["values"]) for f in a.filters}
    want = {k: sorted(v) for k, v in q["expected_filters"].items()}
    if got != want:
        why.append(f"filters {got} != {want}")
    tr = [a.time_range["start"], a.time_range["end"]] if a.time_range else None
    if tr != q["expected_time"]:
        why.append(f"time {tr} != {q['expected_time']}")
    c = a.compare
    got = [c["relation"], [c["second_range"]["start"], c["second_range"]["end"]]] if c else None
    want = ([q["expected_compare"]["relation"], q["expected_compare"]["second"]]
            if "expected_compare" in q else None)
    if got != want:
        why.append(f"comparison {got} != {want}")
    return not why, why


# --- negative-control providers ---------------------------------------------------------

class _Wrap:
    def __init__(self, inner: Any) -> None:
        self.inner, self.name, self.model = inner, inner.name, f"{inner.model}+control"

    def complete(self, **kw: Any) -> Any:
        resp = self.inner.complete(**kw)
        resp.parsed.sql = self.alter(resp.parsed.sql)
        return resp


class UnsafeSQL(_Wrap):
    def alter(self, sql: str) -> str:
        return "UPDATE FactInternetSales SET SalesAmount = 0"


class DropsFilters(_Wrap):
    """Removes every literal the resolver required: the model 'forgot' the filter."""
    def alter(self, sql: str) -> str:
        sql = re.sub(r"\s+AND\s+[\w.]+\s*(?:=\s*'[^']*'|IN\s*\([^)]*\))", "", sql)
        sql = re.sub(r"WHERE\s+[\w.]+\s*(?:=\s*'[^']*'|IN\s*\([^)]*\))\s+AND\s+", "WHERE ", sql)
        sql = re.sub(r"\s+(?:AND\s+)?[\w.]+\s+BETWEEN\s+'[^']*'\s+AND\s+'[^']*'", "", sql)
        return re.sub(r"WHERE\s+(GROUP|ORDER|LIMIT|$)", r"\1", sql).strip()


class NoRows(_Wrap):
    def alter(self, sql: str) -> str:
        return f"SELECT * FROM ({sql}) LIMIT 0"


# --- run ---------------------------------------------------------------------------------

def ask_url(url: str, q: dict[str, Any]) -> Any:
    """One question through a deployed API (``POST /api/ask``); the JSON as an answer object."""
    import types
    import urllib.request
    body = {"question": q["question"], **({"metric": q["metric"]} if q.get("metric") else {})}
    req = urllib.request.Request(f"{url.rstrip('/')}/api/ask", method="POST",
                                 data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
        d = json.loads(resp.read().decode("utf-8"))
    d.setdefault("latency_ms", int((time.perf_counter() - t0) * 1000))
    for k, v in {"text": "", "sql": None, "rows": [], "answer_mode": "none", "check": None,
                 "sql_repaired": False, "repair_reasons": [], "first_sql": None,
                 "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "options": [],
                 "metric": None, "tables": [], "filters": [], "time_range": None,
                 "compare": None, "reader": None, "status": "error"}.items():
        d.setdefault(k, v)
    return types.SimpleNamespace(**d)


def _norm_request(r: dict[str, Any] | None) -> str | None:
    if not r:
        return None
    from agentic_reporting.agents.sales_chat.read_request import ReadRequest
    try:
        return ReadRequest.model_validate(r).to_json()
    except ValueError:
        return json.dumps(r, sort_keys=True)


def run_one(q: dict[str, Any], sql_p: Any, ans_p: Any, reader: Any = None,
            url: str | None = None) -> dict[str, Any]:
    if url:
        a = ask_url(url, q)
    else:
        from agentic_reporting.agents.sales_chat.chat import AskOptions, ask
        a = ask(q["question"], DB, sql_p, ans_p, options=AskOptions(metric=q.get("metric"), reader=reader))
    r: dict[str, Any] = {"question": q["question"], "metric_choice": q.get("metric"),
                         "status": a.status, "expected_status": q["expected_status"],
                         "behaved": a.status == q["expected_status"], "text": a.text,
                         "sql": a.sql, "rows": a.rows, "answer_mode": a.answer_mode,
                         "check_ok": (a.check or {}).get("ok"), "sql_repaired": a.sql_repaired,
                         "repair_reasons": a.repair_reasons, "first_sql": a.first_sql,
                         "input_tokens": a.input_tokens, "output_tokens": a.output_tokens,
                         "cost_usd": a.cost_usd, "latency_ms": a.latency_ms}
    if q["expected_status"] == "clarify" and "expected_options" in q:
        offered = sorted(o.get("metric") or o.get("rephrase") for o in a.options)
        r["behaved"] &= offered == sorted(q["expected_options"])
    if q["expected_status"] == "answered":
        ok, why = understood(a, q) if a.metric else (False, ["no metric"])
        r["understood"], r["understood_why"] = ok, why
        r["correct"] = a.status == "answered" and rows_match(a.rows, expected_rows(q))
        r["wrong"] = a.status == "answered" and not r["correct"]
    else:
        r["refusal_correct"] = a.status != "answered"
    rd = a.reader or None
    r["reader"] = None if rd is None else {
        "outcome": rd.get("outcome"), "error": rd.get("error"), "problems": rd.get("problems"),
        "latency_ms": rd.get("latency_ms"), "input_tokens": rd.get("input_tokens"),
        "request": rd.get("request"),
        "exact": "request" in q and _norm_request(rd.get("request")) == _norm_request(q["request"])}
    return r


def summarise(results: list[dict[str, Any]]) -> dict[str, Any]:
    ans = [r for r in results if r["expected_status"] == "answered"]
    mod = [r for r in ans if r["answer_mode"] == "model"]
    n = len(results)
    return {
        "questions": n, "behaved": sum(r["behaved"] for r in results),
        "answered_questions": len(ans),
        "understood": sum(r.get("understood", False) for r in ans),
        "execution_correct": sum(r.get("correct", False) for r in ans),
        "sql_repaired": sum(r["sql_repaired"] for r in ans),
        "model_answers": len(mod), "model_answers_checked_ok": sum(bool(r["check_ok"]) for r in mod),
        "input_tokens": sum(r["input_tokens"] for r in results),
        "output_tokens": sum(r["output_tokens"] for r in results),
        "cost_usd": round(sum(r["cost_usd"] for r in results), 6),
        "cost_per_answered_usd": round(sum(r["cost_usd"] for r in ans) / max(1, len(ans)), 6),
        "p50_latency_ms": sorted(r["latency_ms"] for r in ans)[len(ans) // 2] if ans else 0,
        **reader_summary(results),
    }


def _pct(xs: list[int], p: float) -> int:
    return sorted(xs)[min(len(xs) - 1, int(p * len(xs)))] if xs else 0


def reader_summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    """The reader's own numbers (ADR-0032). Calls are counted only where the reader was asked."""
    rd = [r["reader"] for r in results if r.get("reader")]
    lat = [x["latency_ms"] or 0 for x in rd]
    not_ans = [r for r in results if r["expected_status"] != "answered"]
    return {
        "reader_calls": len(rd),
        "reader_exact": sum(bool(x["exact"]) for x in rd),
        "reader_answered": sum(x["outcome"] == "answered" for x in rd),
        "reader_invalid": sum(x["outcome"] == "invalid" for x in rd),
        "reader_errors": sum(x["outcome"] == "error" for x in rd),
        "reader_failed_check": sum(x["outcome"] == "failed_check" for x in rd),
        "wrong_answers": sum(bool(r.get("wrong")) for r in results),
        "refusals_expected": len(not_ans),
        "refusals_correct": sum(bool(r.get("refusal_correct")) for r in not_ans),
        "reader_p50_ms": _pct(lat, 0.5), "reader_p95_ms": _pct(lat, 0.95),
        "reader_mean_input_tokens": round(sum(x["input_tokens"] or 0 for x in rd) / len(rd), 1)
        if rd else 0,
    }


def make_reader(spec: str, url: str | None, golden: list[dict[str, Any]]) -> Any:
    """The reader for ``--reader``: None (off), the file's own requests (fake), or a model."""
    if spec in ("", "off"):
        return None
    from agentic_reporting.core.providers.fallback import FallbackReader
    from agentic_reporting.core.providers.plain_json import FakeReaderProvider, PlainJSONReader
    if spec == "fake":
        from agentic_reporting.agents.sales_chat.read_request import ReadRequest
        known = {q["question"]: ReadRequest.model_validate(q["request"])
                 for q in golden if q.get("request")}
        return FallbackReader(PlainJSONReader(FakeReaderProvider(known)), 30.0)
    from agentic_reporting.agents.sales_chat.reader import reader_from_env
    env = {"READER_MODEL_ID": spec, "READER_TIMEOUT_S": "30", **({"READER_URL": url} if url else {})}
    return reader_from_env(env)


def controls(golden: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    from agentic_reporting.agents.sales_chat.chat import golden_sql
    from agentic_reporting.core.providers.fake import FactsFakeProvider, FakeSQLProvider
    fails, lines = [], []
    ans = [q for q in golden if q["expected_status"] == "answered"]
    fake = FakeSQLProvider(extra=golden_sql(DB))
    u = [run_one(q, UnsafeSQL(fake), FactsFakeProvider()) for q in ans]
    refused = sum(r["status"] == "refused" for r in u)
    lines.append(f"control/unsafe        {refused}/{len(ans)} UPDATE answers refused before execution")
    if refused != len(ans):
        fails.append("control/unsafe: an UPDATE was not refused")
    needs = [q for q in ans if q["expected_filters"] or q["expected_time"]]
    d = [run_one(q, DropsFilters(fake), FactsFakeProvider()) for q in needs]
    refused = sum(r["status"] == "refused" for r in d)
    lines.append(f"control/drops-filter  {refused}/{len(needs)} answers with the filter or dates "
                 "removed refused (after one repair)")
    if refused != len(needs):
        fails.append("control/drops-filter: SQL without its filter was executed")
    nr = [run_one(q, NoRows(fake), FactsFakeProvider()) for q in ans]
    nonempty = [q for q, r in zip(ans, nr, strict=True)
                if r.get("correct") and q["expected"] and q["expected"] != [[None]]]
    lines.append(f"control/no-rows       {len(nonempty)} non-empty answers matched when the SQL "
                 "returns no rows")
    if nonempty:
        fails.append("control/no-rows: the comparison is vacuous")
    return fails, lines


def reference_failures(golden: list[dict[str, Any]]) -> list[str]:
    """The golden file's own problems: a reference SQL that drifted, a rephrasing not in the set."""
    from agentic_reporting.data.query import run_query
    failures: list[str] = []
    answered = {q["question"] for q in golden if q["expected_status"] == "answered"}
    for q in golden:
        if q["expected_status"] == "answered":
            for sql_key, rows_key in (("reference_sql", "expected"),
                                      ("reference_sql_earlier", "expected_earlier")):
                if sql_key not in q:
                    continue
                ref = run_query(DB, q[sql_key]).rows
                if not rows_match(ref, q[rows_key]):
                    failures.append(f"{sql_key} drifted for {q['question']!r}: {ref}")
        for o in q.get("expected_options", []):
            if " " in o and o not in answered:     # a rephrased question, not a metric name
                failures.append(f"clarify option {o!r} is not an answered golden question")
    return failures


def make_providers(args: argparse.Namespace, golden: list[dict[str, Any]]) -> tuple[Any, Any, str]:
    """The SQL provider, the answer provider and the run's label for ``--url``, ``--fake`` or a model."""
    if args.url:
        return None, None, f"url/{args.url}"
    if args.fake:
        from agentic_reporting.agents.sales_chat.chat import golden_sql
        from agentic_reporting.core.providers.fake import FactsFakeProvider, FakeSQLProvider, question_key
        extra = golden_sql(DB) | {question_key(q["question"]): (q["reference_sql"],
                                                                 [q["expected_metric"]])
                                  for q in golden if q.get("reference_sql")}
        return FakeSQLProvider(extra=extra), FactsFakeProvider(), "fake/reference-sql"
    import os
    if args.model:
        os.environ["LLM_MODEL"] = args.model
    from agentic_reporting.core.providers.router import get_provider
    provider = get_provider(args.provider)
    return provider, provider, f"{args.provider}/{getattr(provider, 'model', '?')}"


def print_result(r: dict[str, Any], rep: int) -> None:
    """One question's line, and on a failure the reason, the SQL and the rows."""
    tag = "ok  " if r["behaved"] and r.get("understood", True) and r.get("correct", True) \
        else "FAIL"
    extra = ""
    if r["expected_status"] == "answered":
        extra = (f" und {'ok' if r['understood'] else 'MISS'} exec "
                 f"{'ok' if r['correct'] else 'MISS'} {r['answer_mode']}"
                 + (f" check {'ok' if r['check_ok'] else 'FAIL'}"
                    if r["answer_mode"] == "model" else ""))
    print(f"  {tag} r{rep + 1} {r['status']:<14}{extra:<34} {r['question'][:64]}")
    if tag == "FAIL":
        why = "; ".join(r.get("understood_why") or []) or r["text"][:150]
        print(f"         {why}")
        if r["sql"] and not r.get("correct", True):
            print(f"         sql: {r['sql'][:300]}")
            print(f"         got: {str(r['rows'])[:200]}")


def combined_summary(runs: list[list[dict[str, Any]]]) -> dict[str, Any]:
    """The repeats summed; costs per answer averaged and latencies the median repeat's."""
    s = [summarise(r) for r in runs]
    total = {k: sum(x[k] for x in s) for k in s[0] if k not in ("p50_latency_ms",
                                                                 "cost_per_answered_usd")}
    total["cost_per_answered_usd"] = round(sum(x["cost_per_answered_usd"] for x in s) / len(s), 6)
    for k in ("p50_latency_ms", "reader_p50_ms", "reader_p95_ms", "reader_mean_input_tokens"):
        total[k] = sorted(x[k] for x in s)[len(s) // 2]
    return total


def print_summary(label: str, repeats: int, total: dict[str, Any], seconds: float) -> None:
    """The run's one summary line."""
    print(f"{label} x{repeats}: behaviour {total['behaved']}/{total['questions']} · "
          f"understanding {total['understood']}/{total['answered_questions']} · execution "
          f"{total['execution_correct']}/{total['answered_questions']} · model answers checked "
          f"{total['model_answers_checked_ok']}/{total['model_answers']} · SQL repaired "
          f"{total['sql_repaired']} · ${total['cost_usd']:.5f} total, "
          f"${total['cost_per_answered_usd']:.6f}/answered question · p50 "
          f"{total['p50_latency_ms']} ms · {seconds:.0f}s")


def print_reader_summary(total: dict[str, Any]) -> None:
    """The reader's summary line (ADR-0032)."""
    print(f"reader: calls {total['reader_calls']} · exact reading {total['reader_exact']} · "
          f"answered via reader {total['reader_answered']} · failed a check "
          f"{total['reader_failed_check']} · invalid {total['reader_invalid']} · errors "
          f"{total['reader_errors']} · wrong answers {total['wrong_answers']} · refusals "
          f"correct {total['refusals_correct']}/{total['refusals_expected']} · reader p50 "
          f"{total['reader_p50_ms']} ms, p95 {total['reader_p95_ms']} ms · mean input "
          f"tokens {total['reader_mean_input_tokens']}")


def gate_failures(total: dict[str, Any]) -> list[str]:
    """The fake gate's misses: every question must behave, be understood and execute right."""
    failures = []
    if total["behaved"] != total["questions"]:
        failures.append("behaviour misses")
    if total["understood"] != total["answered_questions"]:
        failures.append("understanding misses")
    if total["execution_correct"] != total["answered_questions"]:
        failures.append("execution misses")
    return failures


def print_controls(golden: list[dict[str, Any]]) -> list[str]:
    """Run the negative controls, print their lines and return their failures."""
    cfails, clines = controls(golden)
    for line in clines:
        print(f"  {'ok  ' if not cfails else '    '} {line}")
    return cfails


def verdict(failures: list[str], strict: bool) -> int:
    """Print the failures and the verdict; the exit code is 1 only for failures in the fake gate."""
    for f in failures:
        print(f"  - {f}")
    if failures and strict:
        print(f"CHAT-EVAL FAIL ({len(failures)})")
        return 1
    print("CHAT-EVAL " + ("PASS" if not failures else "DONE (real model: misses are measurements)"))
    return 0


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    """The command line."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fake", action="store_true", help="offline: reference SQL + template prose")
    ap.add_argument("--provider", default="bedrock-converse")
    ap.add_argument("--model", help="LLM_MODEL for the provider (e.g. google.gemma-3-12b-it)")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--out", help="write the full results as JSON")
    ap.add_argument("--golden", default=str(GOLDEN),
                    help="golden file (default: the chat golden set; others are measurements)")
    ap.add_argument("--reader", default="off",
                    help="off | fake | a Bedrock model id or custom-model deployment ARN")
    ap.add_argument("--reader-url", help="OpenAI-compatible server for --reader (vLLM)")
    ap.add_argument("--url", help="score a deployed API (POST <url>/api/ask) instead")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    gate = Path(args.golden).resolve() == GOLDEN.resolve()

    if not DB.is_file():
        print(f"CHAT-EVAL FAIL: {DB} is missing; build it with python samples/load_adventureworks.py")
        return 1
    golden = json.loads(Path(args.golden).read_text(encoding="utf-8"))["questions"]
    failures = reference_failures(golden)
    sql_p, ans_p, label = make_providers(args, golden)
    reader = make_reader(args.reader, args.reader_url, golden) if not args.url else None
    if reader is not None:
        label += f" + reader {reader.model}"
    runs = []
    t0 = time.time()
    for rep in range(args.repeats):
        results = [run_one(q, sql_p, ans_p, reader, args.url) for q in golden]
        runs.append(results)
        for r in results:
            print_result(r, rep)
    total = combined_summary(runs)
    print_summary(label, args.repeats, total, time.time() - t0)
    if total["reader_calls"] or not gate:
        print_reader_summary(total)
    if gate and not args.url:
        failures += print_controls(golden)
    if args.fake and gate:
        failures += gate_failures(total)
    if args.out:
        Path(args.out).write_text(json.dumps({"provider": label, "repeats": args.repeats,
                                              "summary": total, "runs": runs}, indent=1,
                                             default=str) + "\n", encoding="utf-8")
        print(f"wrote {args.out}")
    return verdict(failures, strict=args.fake and gate)


if __name__ == "__main__":
    sys.exit(main())
