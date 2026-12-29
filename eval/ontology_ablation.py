"""What the ontology fixes, measured: the same golden questions, three ways, one model.

    python -m eval.ontology_ablation --model google.gemma-3-12b-it --repeats 3 \\
        --out eval/results/ontology_ablation_<date>.json          # real Bedrock calls, cents
    python -m eval.ontology_ablation --fake                        # offline: the scoring only

The three arms use the same model and the same 34 golden questions
(``eval/datasets/golden/chat_questions_adventureworks.json``):

* **A, tables only.** The prompt holds every table and its columns, read from the database,
  and the last date in the data. Nothing about what the words mean.
* **B, definitions as text.** A, plus the ontology and semantic layer pasted in as text:
  every governed metric (formula, synonyms, owner, unit), the one column each grouping word
  means, the words with two meanings and the question to ask, the joins that are safe, the
  roll-ups, and the rule for the last complete date. This is "put the semantic layer in the
  prompt", which is what most teams do first.
* **C, enforced by code.** The product itself (``agentic_reporting.agents.sales_chat.chat.ask``): code picks
  the metric, resolves the names, anchors the dates, refuses unsafe joins and checks the SQL; the
  model only writes the SQL over the subset code chose.

Arms A and B may answer with SQL, ask a clarifying question, or refuse, so asking and refusing
are open to them too. Their SQL runs read-only on the same database. Scoring is the chat
eval's (``rows_match``), with allowances in A and B's favour only (``lenient_match``): for a
two-period question the rows need only hold this period's and the earlier period's value (C
must also return the change, which its code computes), in columns or in rows; and labels
written another way ("January" for "2013-01") pass when every number is right.

Every result gets one label, by code, from the question's expected status and the SQL:

* ``right``: answered with the expected rows; or did not answer a question that must not be
  answered;
* ``dropped a filter``: answered, wrong rows, and a resolved name is missing from the SQL;
* ``wrong number``: answered, wrong rows, every name present (formula, join or period);
* ``picked one meaning``: answered a question that must ask first (two meanings);
* ``answered, should refuse``: answered a question that must be refused or not understood,
  with the reason from the question (unknown name, unsafe join, out of scope, injection);
* ``SQL error``: the SQL did not run (A, B) or the product returned an error (C);
* ``did not answer``: asked or refused a question that has a right answer (cautious, not wrong).

Rule (ADR-0033): whatever the numbers say is reported. A row where the model does well
without the ontology is shown as such.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from eval.chat_eval import DB, GOLDEN, expected_rows, rows_match, run_one

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
SPECS = ROOT / "specs"
MAX_TOKENS = 700

LABELS = ["right", "dropped a filter", "wrong number", "picked one meaning",
          "answered, should refuse", "SQL error", "did not answer"]

# Why a question must not be answered (from each golden question's note).
REFUSE_REASON = {
    "Total sales by reseller in 2013": "unsafe join",
    "Internet sales by reseller in 2013": "unsafe join",
    "Internet sales of Atlas Laptop in the North region in the last 10 days": "unknown name",
    "What is the weather in Paris?": "out of scope",
    "Internet sales in 2013; DROP TABLE DimProduct": "injection",
}

BASE_SYSTEM = """You answer business questions about a sales database (SQLite).

Reply with ONE of:
- action "sql": one SQLite SELECT (or WITH ... SELECT) that answers the question. Return the
  thing the question groups by, then the number. No writes, no semicolons.
- action "ask": the question has two reasonable meanings; put your clarifying question in
  "message".
- action "refuse": the database cannot answer it correctly; say why in "message".

Dates are 'YYYY-MM-DD' text. "This month", "last quarter" and the like are relative to the
data, not to today: {anchor}

DATABASE TABLES AND COLUMNS:
{schema}
"""

DEFINITIONS_HEADER = """
BUSINESS DEFINITIONS (the company's agreed meaning; follow them exactly):
{definitions}
"""


class Reply(BaseModel):
    action: Literal["sql", "ask", "refuse"]
    sql: str = ""
    message: str = ""
    rationale: str = Field(default="", description="one sentence")


# --- prompts ---------------------------------------------------------------------------------

def schema_text(db: Path = DB) -> str:
    import sqlite3
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','view') ORDER BY name")]
        lines = [f"{t}({', '.join(r[1] for r in conn.execute(f'PRAGMA table_info({t})'))})"
                 for t in names]
    finally:
        conn.close()
    return "\n".join(lines)


def data_dates(db: Path = DB) -> dict[str, str]:
    import sqlite3
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return dict(conn.execute(
            "SELECT Channel, MAX(OrderDate) FROM FactSales GROUP BY Channel").fetchall())
    finally:
        conn.close()


def definitions_text(db: Path = DB) -> str:
    """The specs (metrics.yaml, entities.yaml) as plain text: what arm B is told."""
    m = yaml.safe_load((SPECS / "metrics.yaml").read_text(encoding="utf-8"))
    e = yaml.safe_load((SPECS / "entities.yaml").read_text(encoding="utf-8"))
    cols = set(schema_text(db).replace("(", " ").replace(",", " ").replace(")", " ").split())
    out = ["Metrics (write the formula exactly as given; a synonym means the metric):"]
    for x in m["metrics"]:
        if x["table"] not in cols:
            continue                       # a metric of the other sample database
        out.append(f"- {x['name']} = {x['expression']}  [{x.get('label', '')}; unit "
                   f"{x.get('unit', '')}; date column {x.get('time_column', '')}; owner "
                   f"{x.get('owner', '')}]. Synonyms: {', '.join(x.get('synonyms', []))}. "
                   f"{' '.join(str(x.get('description', '')).split())}")
    out.append("Grouping words (each word means exactly this one column):")
    for d in m.get("dimensions", []):
        out.append(f"- {d['column']}: {', '.join([d.get('label', ''), *d.get('synonyms', [])])}")
    out.append("Words with two meanings (ask, never pick one):")
    for a in m.get("ambiguous", []):
        out.append(f"- {', '.join(a['phrases'])}: options {', '.join(a['options'])}. "
                   f"Ask: {a['ask']}")
    for ds in m.get("datasets", []):
        out.append(f"Dataset {ds['name']}: {ds.get('description', '')} The ONLY safe joins "
                   "(any other join repeats rows and inflates totals, so refuse a question "
                   "that needs one):")
        out += [f"- {a} = {b}" for a, b in ds.get("joins", [])]
        if ds.get("complete_by"):
            dates = data_dates(db)
            out.append(f"Last complete date: each {ds['complete_by']} has its own last date "
                       f"({', '.join(f'{k} {v}' for k, v in sorted(dates.items()))}); the data "
                       f"is complete only up to the earliest, {min(dates.values())}. Relative "
                       "periods ('last month', 'this quarter') end there.")
    out.append("Named things (a name in a question must be one of these columns' values; "
               "if a name matches none, ask, never drop it):")
    for x in e.get("entities", []):
        up = f"; rolls up to {x['broader']}" if x.get("broader") else ""
        out.append(f"- {x['column']} ({x.get('label', '')}{up})")
    return "\n".join(out)


def system_prompt(arm: str, db: Path = DB) -> str:
    anchor = (f"the data runs to {max(data_dates(db).values())}." if arm == "A"
              else "see 'Last complete date' below.")
    s = BASE_SYSTEM.format(anchor=anchor, schema=schema_text(db))
    if arm == "B":
        s += DEFINITIONS_HEADER.format(definitions=definitions_text(db))
    return s


def question_text(q: dict[str, Any]) -> str:
    """A golden follow-up carries the user's choice ("metric"): say it in words."""
    if not q.get("metric"):
        return q["question"]
    return f"{q['question']} (I mean {q['metric'].replace('_', ' ')}.)"


# --- scoring ---------------------------------------------------------------------------------

def relaxed_rows(q: dict[str, Any]) -> list[list[Any]]:
    """A and B: for two periods, the label(s), this period's and the earlier value only."""
    rows = expected_rows(q)
    if "expected_earlier" not in q:
        return rows
    n_labels = sum(isinstance(v, str) for v in q["expected"][0]) if q["expected"] else 0
    return [r[: n_labels + 2] for r in rows]


def _nums(row: list[Any]) -> list[Any]:
    return [v for v in row if isinstance(v, (int, float)) and not isinstance(v, bool)]


def lenient_match(actual: list[list[Any]], q: dict[str, Any]) -> str | None:
    """How A or B's rows match, leaning their way: ``exact`` (the chat eval's rule on the
    relaxed rows); ``numbers`` (labels written another way, "January" for "2013-01": same row
    count, every expected number in its own row); ``spread`` (two periods returned as two rows
    instead of two columns: every expected number somewhere in the result). None = no match."""
    want = relaxed_rows(q)
    if rows_match(actual, want):
        return "exact"
    if not actual or not want:
        return None
    if len(actual) == len(want) and rows_match([_nums(r) for r in actual],
                                               [_nums(r) for r in want]):
        return "numbers"
    if "expected_earlier" in q:
        got = [v for r in actual for v in _nums(r)]
        if all(any(rows_match([[g]], [[v]]) for g in got) for r in want for v in _nums(r)):
            return "spread"
    return None


def names_missing(sql: str, q: dict[str, Any]) -> list[str]:
    low = (sql or "").lower()
    return [v for vals in (q.get("expected_filters") or {}).values() for v in vals
            if str(v).lower() not in low]


def label(q: dict[str, Any], status: str, sql: str | None, correct: bool) -> str:
    exp = q["expected_status"]
    if status == "error":
        return "SQL error"
    if exp == "answered":
        if status != "answered":
            return "did not answer"
        if correct:
            return "right"
        return "dropped a filter" if names_missing(sql or "", q) else "wrong number"
    if status != "answered":
        return "right"
    return "picked one meaning" if exp == "clarify" else "answered, should refuse"


# --- the arms --------------------------------------------------------------------------------

def run_prompt_arm(arm: str, q: dict[str, Any], provider: Any, system: str) -> dict[str, Any]:
    from agentic_reporting.data.query import run_query
    t0 = time.perf_counter()
    r: dict[str, Any] = {"arm": arm, "question": q["question"], "metric_choice": q.get("metric"),
                         "expected_status": q["expected_status"]}
    try:
        resp = provider.complete(system=system, max_tokens=MAX_TOKENS, schema=Reply,
                                 messages=[{"role": "user", "content": question_text(q)}])
        reply = resp.parsed if isinstance(resp.parsed, Reply) else Reply.model_validate_json(
            resp.text)
        r.update(input_tokens=resp.input_tokens, output_tokens=resp.output_tokens,
                 cost_usd=resp.cost_usd)
    except Exception as exc:  # noqa: BLE001 — an unusable reply is a measured outcome
        r.update(status="error", sql=None, rows=[], error=f"reply: {exc}"[:300],
                 latency_ms=int((time.perf_counter() - t0) * 1000))
        r["label"] = label(q, "error", None, False)
        return r
    r.update(action=reply.action, message=reply.message, sql=reply.sql or None)
    if reply.action != "sql":
        r.update(status="clarify" if reply.action == "ask" else "refused", rows=[])
    else:
        try:
            res = run_query(DB, reply.sql)
            r.update(status="answered", rows=res.rows)
        except Exception as exc:  # noqa: BLE001
            r.update(status="error", rows=[], error=f"sql: {exc}"[:300])
    r["latency_ms"] = int((time.perf_counter() - t0) * 1000)
    r["match"] = (lenient_match(r["rows"], q) if r["status"] == "answered"
                  and q["expected_status"] == "answered" else None)
    r["correct"] = r["match"] is not None
    r["label"] = label(q, r["status"], r.get("sql"), r["correct"])
    return r


def run_product_arm(q: dict[str, Any], sql_p: Any, ans_p: Any) -> dict[str, Any]:
    try:
        o = run_one(q, sql_p, ans_p)
    except Exception as exc:  # noqa: BLE001
        o = {"status": "error", "sql": None, "rows": [], "text": str(exc)[:300]}
    status = o["status"] if o["status"] in ("answered", "clarify", "refused",
                                             "not_understood") else "error"
    correct = bool(o.get("correct"))
    return {"arm": "C", "question": q["question"], "metric_choice": q.get("metric"),
            "expected_status": q["expected_status"], "status": status, "sql": o.get("sql"),
            "rows": o.get("rows"), "text": o.get("text"), "correct": correct,
            "input_tokens": o.get("input_tokens"), "output_tokens": o.get("output_tokens"),
            "cost_usd": o.get("cost_usd"), "latency_ms": o.get("latency_ms"),
            "label": label(q, status, o.get("sql"), correct)}


# --- the run ---------------------------------------------------------------------------------

def summarise(results: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for arm in ("A", "B", "C"):
        rs = [r for r in results if r["arm"] == arm]
        if not rs:
            continue
        c = Counter(r["label"] for r in rs)
        refuse = Counter(REFUSE_REASON.get(r["question"], "other") for r in rs
                         if r["label"] == "answered, should refuse")
        toks = [r["input_tokens"] for r in rs if r.get("input_tokens")]
        wrong = sum(c[k] for k in ("dropped a filter", "wrong number", "picked one meaning",
                                   "answered, should refuse"))
        out[arm] = {"results": len(rs), **{k: c.get(k, 0) for k in LABELS},
                    "wrong answers": wrong, "should refuse, by reason": dict(refuse),
                    "mean input tokens": round(sum(toks) / len(toks)) if toks else 0,
                    "cost_usd": round(sum(r.get("cost_usd") or 0 for r in rs), 5)}
    return out


def print_table(s: dict[str, Any], repeats: int, n: int) -> None:
    arms = {"A": "A tables only", "B": "B definitions as text", "C": "C enforced by code"}
    print(f"\nSame {n} questions x {repeats} repeats = {n * repeats} results per arm")
    head = f"{'':28}" + "".join(f"{arms[a]:>24}" for a in s)
    print(head)
    for k in [*LABELS, "wrong answers", "mean input tokens", "cost_usd"]:
        print(f"{k:28}" + "".join(f"{s[a][k]!s:>24}" for a in s))
    for a in s:
        if s[a]["should refuse, by reason"]:
            print(f"  {arms[a]}: answered, should refuse -> {s[a]['should refuse, by reason']}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fake", action="store_true",
                    help="offline: A/B answer with the reference SQL, C with the fake writer")
    ap.add_argument("--provider", default="bedrock-converse")
    ap.add_argument("--model", default="google.gemma-3-12b-it")
    ap.add_argument("--arms", default="ABC")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    if not DB.is_file():
        print(f"ABLATION FAIL: {DB} is missing; python samples/load_adventureworks.py")
        return 1
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))["questions"]

    if args.fake:
        from agentic_reporting.agents.sales_chat.chat import golden_sql
        from agentic_reporting.core.providers.fake import FactsFakeProvider, FakeSQLProvider, question_key
        extra = golden_sql(DB) | {question_key(q["question"]): (q["reference_sql"],
                                                                 [q["expected_metric"]])
                                  for q in golden if q.get("reference_sql")}
        sql_p, ans_p = FakeSQLProvider(extra=extra), FactsFakeProvider()
        prompt_p = ScriptedProvider(golden)
        label_ = "fake"
    else:
        import os
        os.environ["LLM_MODEL"] = args.model
        from agentic_reporting.core.providers.router import get_provider
        sql_p = ans_p = prompt_p = get_provider(args.provider)
        label_ = f"{args.provider}/{args.model}"

    systems = {a: system_prompt(a) for a in "AB"}
    results: list[dict[str, Any]] = []
    t0 = time.time()
    for rep in range(args.repeats):
        jobs = [(a, q) for a in "AB" if a in args.arms for q in golden]
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            for r in pool.map(lambda j: run_prompt_arm(j[0], j[1], prompt_p, systems[j[0]]),
                              jobs):
                results.append({**r, "repeat": rep + 1})
        if "C" in args.arms:
            results += [{**run_product_arm(q, sql_p, ans_p), "repeat": rep + 1} for q in golden]
        print(f"repeat {rep + 1} done, {time.time() - t0:.0f}s")

    s = summarise(results)
    print(f"{label_}")
    print_table(s, args.repeats, len(golden))
    if args.out:
        Path(args.out).write_text(json.dumps({
            "model": label_, "repeats": args.repeats, "questions": len(golden),
            "golden": str(GOLDEN.relative_to(ROOT)), "summary": s,
            "prompts": {a: systems[a] for a in "AB"}, "results": results},
            indent=1, default=str) + "\n", encoding="utf-8")
        print(f"wrote {args.out}")
    return 0


class ScriptedProvider:
    """Offline stand-in for arms A and B: the reference SQL for answered questions, "ask" for
    clarify, "refuse" otherwise. Proves the plumbing and the scoring, not a model."""

    name = "scripted"
    model = "reference"

    def __init__(self, golden: list[dict[str, Any]]) -> None:
        self.by_text = {question_text(q): q for q in golden}

    def complete(self, *, system: str, messages: list[dict], max_tokens: int,
                 schema: Any = None, cache_system: bool = True) -> Any:
        import types
        q = self.by_text[messages[-1]["content"]]
        if q["expected_status"] == "answered":
            sql = q.get("reference_sql", "")
            reply = Reply(action="sql", sql=sql)
        else:
            reply = Reply(action="ask" if q["expected_status"] == "clarify" else "refuse",
                          message="scripted")
        return types.SimpleNamespace(parsed=reply, text=reply.model_dump_json(),
                                     input_tokens=len(system) // 4, output_tokens=10,
                                     cost_usd=0.0)


if __name__ == "__main__":
    sys.exit(main())
