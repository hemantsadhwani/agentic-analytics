"""Do long investigations end, find the part, and cost what their books say? (ADR-0049)

    python -m eval.long_investigation_eval --fake                       # offline, $0
    python -m eval.long_investigation_eval --max-usd 1.20 --out eval/results/<name>.json

Each question is one whole job in this process: the definition Terraform deploys
(``eval/state_machine.py`` runs it), the real desk, steps, agents, checker and writer. In place of
AWS: the state table, the files, the case index and the sign-in service are in memory, so a run with
real models writes nothing to AWS. It calls Amazon Bedrock only.

**The questions** are development questions only (split ``dev`` and ``dev_hard`` of the
investigation golden set), one with no part that stands out, and one asked again in other words. They
run in this order. **The harness itself approves every answer**, right or wrong, so a later question can
meet an earlier case. "Approved" here says that a job reached its end; it is no person's judgement.

**One worker dies in every job.** The reply of the job's first ``write`` step is lost after its work,
and Step Functions runs the step again. The model must not be asked, or paid, a second time.

**Reported for each job:** why the rounds ended, rounds, model calls, dollars in the books, dollars
measured at the models, seconds, the label of ``eval/investigate_eval.label`` (by code), and the
similar cases used. ``--fake`` proves the harness, not a model: there the label is not judged.

**Similarity.** With real models the run also measures the embedder on pairs of questions written
here: the same question in other words, the same metric for another place or month, and other
questions. It only reports; the limit in ``long.yaml`` was set before the first run.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from eval.investigate_eval import DB, HARD, ROOT, load_golden, promotion_discounts
from eval.investigate_eval import label as judge
from eval.state_machine import Died, StateMachine, definition

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DEFINITION = ROOT / "infra" / "modules" / "app" / "long_investigation.asl.json.tftpl"
GOLDEN = HARD.with_name("investigate_questions_adventureworks.json")
SPLITS = ("dev", "dev_hard")                      # never a held-out question
CASES = ("x01", "x02", "x03", "x04", "x05", "x06", "x07", "i01", "i04", "i09", "i12")
SPREAD = {"id": "spread", "split": "dev",
          "question": "Why did total units of Components grow in January 2013?"}
AGAIN = {"id": "x01-again", "split": "dev", "same_as": "x01",
         "question": "What drove the drop in Bikes sales in Europe in June 2012?"}
WAIT = 7 * 86400
LONGEST_JOB_USD = 0.06                            # the job's cap, and the calls in flight when it is reached

# Pairs of questions: the same thing asked twice, the same metric for another place or month, and two
# different things.
ONE = "Why did Bikes sales in Europe fall in June 2012?"
TWO = "Why did total sales fall in December 2013?"
THREE = "Why did total sales in Europe jump in Q1 2013?"
SAME = [(ONE, "What drove the drop in Bikes sales in Europe in June 2012?"),
        (ONE, "Why was there a fall in European bike sales in June 2012?"),
        (TWO, "What is behind the drop in total sales in December 2013?"),
        (THREE, "Why did European sales rise so much in the first quarter of 2013?")]
NEAR = [(ONE, "Why did Bikes sales in Europe fall in August 2013?"),
        (ONE, "Why did Bikes sales in North America fall in June 2012?"),
        (TWO, "Why did total sales fall in January 2014?"),
        (THREE, "Why did total sales in Pacific jump in Q2 2012?")]
OTHER = [(ONE, "Why did Accessories sales in Canada grow in March 2013?"),
         (TWO, "Why did Clothing sales in Australia grow in Q2 2013?"),
         (THREE, "Why did Components sales in the United States fall in August 2012?"),
         (ONE, "Why did total sales grow in Q4 2012?")]


# --- one deployment, in memory -----------------------------------------------------------------------

@dataclass
class Meter:
    """A model provider, with what its replies cost. ``spent`` is shared by every meter of a run."""
    inner: Any
    spent: list[float]
    lock: Any = field(default_factory=threading.Lock)

    def complete(self, **named: Any) -> Any:
        reply = self.inner.complete(**named)
        with self.lock:
            self.spent.append(reply.cost_usd)
        return reply

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


class Files(dict[str, bytes]):
    """The large results, with the calls of ``agentic_reporting.blobs``."""

    def put(self, key: str, data: bytes, content_type: str) -> str:
        self[key] = data
        return key


@dataclass
class Site:
    """The parts of one deployment."""
    desk: Any
    read: Any
    machine: StateMachine
    cases: Any
    embedder: Any
    spent: list[float]
    planner_model: str
    lost: set[str] = field(default_factory=set)                  # jobs whose write step lost its reply
    repeats: dict[str, float] = field(default_factory=dict)      # what that step cost the second time

    def usd(self) -> float:
        return sum(self.spent) + self.embedder.cost_usd


def models(fake: bool) -> tuple[Any, Any, Any]:
    """``(the chat's model, the planner and writer, the embedder)``."""
    from agentic_reporting.chat import get_providers
    from agentic_reporting.embeddings import get_embedder
    from agentic_reporting.investigate.investigator import planner_provider
    chat_model, _ = get_providers("fake" if fake else "bedrock-converse", DB)
    return chat_model, planner_provider(chat_model), get_embedder("fake" if fake else "titan")


def documents(model: Any, embedder: Any) -> Any:
    from agentic_reporting.chat import Documents
    from agentic_reporting.doc_index import memory_index
    from agentic_reporting.documents import load_chunks
    chunks, _ = load_chunks(DB)
    index = memory_index(embedder)
    index.sync(chunks)
    return Documents(chunks, model, index)


def build(fake: bool, chat: Any = None, planner: Any = None, embedder: Any = None) -> Site:
    from agentic_reporting.chat_limits import Limits
    from agentic_reporting.day_budget import MemoryBudget
    from agentic_reporting.investigate.investigator import Investigator
    from agentic_reporting.long_investigation import rules, steps
    from agentic_reporting.long_investigation.access import StaticDirectory
    from agentic_reporting.long_investigation.bench import Bench
    from agentic_reporting.long_investigation.cases import CaseIndex, Cases
    from agentic_reporting.long_investigation.desk import Desk
    from agentic_reporting.long_investigation.ledger import Ledger
    from agentic_reporting.long_investigation.question import Reader
    from agentic_reporting.long_investigation.records import Records
    from agentic_reporting.long_investigation.states import StepFunctions
    from agentic_reporting.store.memory import MemoryStore
    from agentic_reporting.vectors_memory import MemoryVectors
    if chat is None:
        chat, planner, embedder = models(fake)
    spent: list[float] = []
    chat, planner = Meter(chat, spent), Meter(planner, spent)
    limits = rules.load().model_copy(update={"jobs_per_day": 1000})       # one asker asks them all
    store = MemoryStore()
    records, ledger = Records(store, limits), Ledger(store, Files(), MemoryBudget(10_000, 100.0))
    cases = Cases(store, CaseIndex(MemoryVectors(), "memory", "cases", embedder), limits)
    people = StaticDirectory({"asker": {"sales"}, "approver": {"sales", "approver"}})
    site = Site(None, Reader(DB, chat, chat), StateMachine(definition(
        DEFINITION, function_arn="fn", step_seconds=330, parallel=4, wait_seconds=WAIT,
        job_seconds=WAIT + 8 * 3600), lambda payload: step(payload)), cases, embedder, spent,
                getattr(planner, "model", "?"))
    states = StepFunctions("machine", site.machine)
    bench = Bench(records, ledger, Investigator(DB, planner, docs=documents(chat, embedder)), people, states,
                  limits, cases=cases)
    site.desk = Desk(records, ledger, people, states, limits, cases=cases,
                     limits=Limits(per_minute=1000, calls_per_day=1000, usd_per_day=100.0))

    def step(payload: dict[str, Any]) -> dict[str, Any]:
        before, job = site.usd(), payload["job"]
        reply = steps.run_step(bench, payload)
        if payload["step"] != "write":
            return reply
        if job not in site.lost:
            site.lost.add(job)
            raise Died()
        site.repeats[job] = round(site.usd() - before, 8)
        return reply
    return site


# --- one question ------------------------------------------------------------------------------------

def caller(name: str) -> Any:
    from agentic_reporting.identity import User
    from agentic_reporting.long_investigation.desk import Caller
    return Caller(User(name, name=name), name)


def cause_words() -> list[str]:
    from agentic_reporting.investigate.playbook import load
    return list(load().rules.cause_words)


def run_one(site: Site, case: dict[str, Any], judged: bool) -> dict[str, Any]:
    """One job from its question to its approval, and what was measured."""
    before, started = site.usd(), time.perf_counter()
    job_id = site.desk.start(caller("asker"), case["question"], None, site.read).id
    site.machine.run(job_id)
    seconds = time.perf_counter() - started
    view = site.desk.view(caller("approver"), job_id)
    row = {"case": case["id"], "split": case["split"], "question": case["question"], "status": view.status,
           "why": view.why, "rounds_ended": view.rounds_ended, "rounds": view.round, "tasks": len(view.tasks),
           "seconds": round(seconds, 1), "model_calls": view.model_calls, "worker_died": job_id in site.lost,
           "repeat_usd": site.repeats.get(job_id)}
    if view.status == "waiting":
        row |= answered(view, case, judged)
        site.desk.decide(caller("approver"), job_id, "approve", "")
        site.machine.run(job_id)
        view = site.desk.view(caller("asker"), job_id)
        row["status"] = view.status
        row["case_saved"] = site.cases.read(job_id, {"sales"}) is not None
    row |= {"books_usd": view.spent_usd, "measured_usd": round(site.usd() - before, 6)}
    return row


def answered(view: Any, case: dict[str, Any], judged: bool) -> dict[str, Any]:
    investigation = view.answer.investigation.model_dump()
    out = {"text": view.answer.text, "similar": [case.model_dump() for case in view.answer.similar]}
    if judged and "label_rules" in case:
        findings = investigation["findings"]
        shown = {"status": "answered", "route": "investigate", "text": view.answer.text, "findings": findings,
                 "lines": [line for finding in findings for line in finding.get("lines") or []]}
        out["label"], out["evidence"] = judge(case, shown, cause_words(), promotion_discounts())
    return out


# --- the embedder ------------------------------------------------------------------------------------

def similarity(embedder: Any) -> dict[str, Any]:
    """The cosine of each pair above, as the case index measures it."""
    from agentic_reporting.embeddings import cosine
    from agentic_reporting.long_investigation.rules import load

    def of(pairs: list[tuple[str, str]]) -> list[float]:
        return sorted(round(cosine(*embedder.embed([one, other], kind="query")), 3) for one, other in pairs)
    return {"same_question": of(SAME), "another_place_or_month": of(NEAR), "another_question": of(OTHER),
            "limit": load().min_similarity}


# --- main --------------------------------------------------------------------------------------------

def questions(wanted: list[str] | None = None) -> list[dict[str, Any]]:
    golden = {case["id"]: case for case in load_golden(GOLDEN)["cases"] if case["split"] in SPLITS}
    cases = [golden[case_id] for case_id in CASES]
    again = {**golden[AGAIN["same_as"]], **AGAIN}
    everything = [*cases, SPREAD, again]
    return [case for case in everything if wanted is None or case["id"] in wanted]


def summary(rows: list[dict[str, Any]], stopped: str) -> dict[str, Any]:
    labels = [row["label"] for row in rows if "label" in row]
    dollars, seconds = [row["books_usd"] for row in rows], sorted(row["seconds"] for row in rows)
    in_books = all(abs(row["books_usd"] - row["measured_usd"]) < 0.0001 for row in rows)
    return {"jobs": len(rows), "approved_by_the_harness": sum(row["status"] == "approved" for row in rows),
            "right": f"{labels.count('right')}/{len(labels)}", "books_match_the_models": in_books,
            "a_repeated_step_paid_again": any(row["repeat_usd"] for row in rows),
            "mean_usd": round(sum(dollars) / len(rows), 6), "highest_usd": max(dollars),
            "middle_seconds": seconds[len(rows) // 2], "longest_seconds": seconds[-1],
            "most_rounds": max(row["rounds"] for row in rows), "stopped": stopped}


def run_all(site: Site, cases: list[dict[str, Any]], max_usd: float, judged: bool,
            say: Callable[[str], None]) -> tuple[list[dict[str, Any]], str]:
    """Every question in turn. Stops before a job that could pass ``max_usd``."""
    rows: list[dict[str, Any]] = []
    for case in cases:
        if site.usd() + LONGEST_JOB_USD > max_usd:
            return rows, f"stopped before {case['id']}: ${site.usd():.4f} spent of ${max_usd}"
        row = run_one(site, case, judged)
        rows.append(row)
        say(f"{row['case']:10} {row['status']:9} {row['rounds_ended']:12} rounds {row['rounds']} "
            f"calls {row['model_calls']:2} ${row['books_usd']:.5f} {row['seconds']:6.1f}s "
            f"{row.get('label', '')} {[case['holds'] for case in row.get('similar', [])]}")
    return rows, ""


def commit() -> str:
    done = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    return done.stdout.strip() or "?"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fake", action="store_true", help="scripted models, offline, $0")
    parser.add_argument("--max-usd", type=float, default=1.0)
    parser.add_argument("--only", help="case ids, comma separated")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    site = build(args.fake)
    pairs = None if args.fake else similarity(site.embedder)
    rows, stopped = run_all(site, questions(args.only.split(",") if args.only else None),
                            args.max_usd, not args.fake, print)
    if not rows:
        print(stopped or "no question chosen")
        return 1
    result = {"what": "long investigations, whole jobs in one process (ADR-0049); nothing written to AWS",
              "date": datetime.now(UTC).date().isoformat(), "commit": commit(),
              "models": f"{site.planner_model}; {site.embedder.model_id}", "spent_usd": round(site.usd(), 6),
              "summary": summary(rows, stopped), "similarity": pairs, "jobs": rows}
    print(json.dumps({"spent_usd": result["spent_usd"], **result["summary"], "similarity": pairs}, indent=1))
    if args.out:
        text = json.dumps(result, indent=1, ensure_ascii=False) + "\n"
        args.out.write_text(text, encoding="utf-8", newline="\n")
    ended = all(row["status"] == "approved" and row["worker_died"] and not row["repeat_usd"] for row in rows)
    return 0 if ended and not stopped else 1


if __name__ == "__main__":
    sys.exit(main())
