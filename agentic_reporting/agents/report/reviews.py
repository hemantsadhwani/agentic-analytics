"""What a reviewer did at the gate, kept section by section (ADR-0027).

The audit row (``audit.py``) says who decided a report. This record says what they decided
about each section, so training data can be built from it:

| Field | Meaning |
|---|---|
| ``skill``, ``skill_version`` | which report, and the hash of its folder |
| ``section_id``, ``heading``, ``instruction``, ``max_words`` | what the model was asked |
| ``query`` | the facts table the model saw (columns, rows, facts, dates_ok) |
| ``draft_text`` | the model's text after the one repair, before any edit |
| ``published_text`` | the text on the published page; None if rejected or not drafted |
| ``edited``, ``reason`` | did the reviewer change it, and why (``approval.REASON_CODES``) |
| ``reviewer``, ``model``, ``decided_at``, ``report_month`` | who, which model, when, which month |

Where it lives: owner ``org``, kind ``gate_review``, key = the thread id, ONE item per report
with a ``sections`` list. Written with ``PutOptions(create_only=True)``, so a replay after a crash writes
no second record (the same rule as the audit row). Only decisions a person made are kept; a
``--no-gate`` run had no reviewer.

A store query returns at most 200 items, so ``all_reviews`` reads at most 200 reports. The
replay is about 30 (23 monthly, 7 quarterly). For more, export to JSONL as you go.

    python -m agentic_reporting.agents.report.reviews list   --store sqlite:///.agentic_reporting/state.sqlite
    python -m agentic_reporting.agents.report.reviews export --store dynamodb://aref-dev-state
        --out reviews.jsonl
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from agentic_reporting.core import feedback, prompts, tracing
from agentic_reporting.core.feedback_record import Signal, Subject, as_name
from agentic_reporting.core.identity import valid_user_id
from agentic_reporting.core.release_record import current_release
from agentic_reporting.core.store.base import MAX_LIMIT, ORG, PutOptions, StateStore

KIND = "gate_review"
AGENT = "report"
SCHEMA = 1
QUERY_KEYS = ("columns", "rows", "facts", "dates_ok", "truncated")
_MONTH = re.compile(r"^(\d{4})-(\d{2})(?:-\d{2})?$")
_QUARTER = re.compile(r"^Q([1-4]) (\d{4})$")


def report_month(state: dict[str, Any]) -> str | None:
    """The latest month the report's SQL facts are about, ``YYYY-MM``, or None.

    The report month is not an input: the queries find it from the data (``_period.sql``).
    So it is read back from the rows: every cell like ``2013-11`` or ``2013-11-29``, and every
    quarter label like ``Q3 2013`` (read as its last month, ``2013-09``). Forecast sections
    are skipped: their rows are future months."""
    best: str | None = None
    for sec in state.get("spec", {}).get("sections", []):
        if not sec.get("sql"):
            continue
        for row in (state.get("queries", {}).get(sec["id"]) or {}).get("rows") or []:
            for v in row:
                if not isinstance(v, str):
                    continue
                m, q = _MONTH.match(v.strip()), _QUARTER.match(v.strip())
                got = (f"{m.group(1)}-{m.group(2)}" if m and 1 <= int(m.group(2)) <= 12 else
                       f"{q.group(2)}-{3 * int(q.group(1)):02d}" if q else None)
                if got and (best is None or got > best):
                    best = got
    return best


def review_record(state: dict[str, Any], published: str | None) -> dict[str, Any]:
    """The record of one decided report: report fields plus one entry per section."""
    from agentic_reporting.agents.report.render import checked_section
    approved = published is not None
    drafts, edits = state.get("drafts") or {}, state.get("edits") or {}
    checks, failures = state.get("checks") or {}, state.get("draft_failures") or {}
    sections = []
    for sec in state["spec"]["sections"]:
        sid, d, e = sec["id"], drafts.get(sec["id"]), edits.get(sec["id"])
        q = (state.get("queries") or {}).get(sid) or {}
        cs = checked_section(state, sec) if approved and d else None
        sections.append({
            "section_id": sid, "heading": sec["heading"], "instruction": sec["prompt"],
            "max_words": sec["max_words"], "rows_from": "forecast" if sec.get("source") else "sql",
            "query": {k: q.get(k) for k in QUERY_KEYS},
            "forecast_meta": (state.get("forecast_meta") or {}).get(sid),
            "draft_text": e["draft_text"] if e else (d["text"] if d else None),
            "draft_ok": e["draft_ok"] if e else bool((checks.get(sid) or {}).get("ok")),
            "repaired": sid in (state.get("repaired") or []),
            "not_drafted": failures.get(sid) if d is None else None,
            "published_text": cs["text"] if cs else None,
            "published_unverified": len(cs["removed"]) if cs else 0,
            "edited": e is not None, "reason": e["reason"] if e else None,
        })
    return {
        "schema": SCHEMA, "source": "gate", "thread": state.get("thread") or "?",
        "skill": state.get("skill") or state.get("spec_name") or "?",
        "skill_version": state.get("spec_version") or "?",
        "skill_checks": state.get("skill_checks"),
        "decision": "approved" if approved else "rejected",
        "reviewer": state.get("decided_by") or "?", "started_by": state.get("started_by") or "?",
        "model": state.get("model_label") or "?", "decided_at": state.get("decided_at"),
        "report_month": report_month(state), "note": state.get("decision_note") or "",
        "sections": sections,
    }


def record(store: StateStore, rec: dict[str, Any]) -> bool:
    """Write one report's review, and tell it as feedback. False if this thread already has one (a replay)."""
    first = store.put(ORG, KIND, rec["thread"], rec, PutOptions(create_only=True))
    if first:
        _give_feedback(rec)
    return first


def _give_feedback(rec: dict[str, Any]) -> None:
    """The reviewer's yes or no, and the reason of each edit, once per reason (ADR-0056). The texts stay in
    the review. The release is the one that runs now: a report is decided days after it was drafted."""
    decision: Signal = "approve" if rec["decision"] == "approved" else "reject"
    told: list[tuple[Signal, str | None]] = [(decision, None)]
    told += [("edit", reason) for reason in sorted({s["reason"] for s in rec["sections"] if s["edited"]})]
    origin = {"agent": AGENT, "release": current_release(), "trace_id": tracing.trace_id(),
              "prompt": asdict(prompts.load(AGENT, "draft").ref),
              "model": as_name(rec["model"].rpartition("/")[2])}
    for signal, reason in told:
        feedback.note(signal, reason, Subject(kind="report", id=rec["thread"]), _giver(rec), origin)


def _giver(rec: dict[str, Any]) -> str:
    """The reviewer as feedback names them: a signed-in person by their id, a local name as the desk."""
    return f"u:{rec['reviewer']}" if valid_user_id(rec["reviewer"]) else "system:report"


def all_reviews(store: StateStore, limit: int = MAX_LIMIT) -> list[dict[str, Any]]:
    """Every stored review, at most ``limit`` (and at most 200) reports."""
    return [body for _, body in store.query(ORG, KIND, newest_first=False, limit=limit)]


def flatten(rec: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per section: the report's fields with the section's fields."""
    top = {k: v for k, v in rec.items() if k != "sections"}
    return [{**top, **sec} for sec in rec.get("sections") or []]


def write_jsonl(rows: list[dict[str, Any]], path: str | Path) -> int:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    return len(rows)


def export(store: StateStore, path: str | Path) -> int:
    """Write every stored review to ``path`` as JSONL, one section per line."""
    return write_jsonl([row for rec in all_reviews(store) for row in flatten(rec)], path)


def main(argv: list[str] | None = None) -> int:
    from agentic_reporting.core.store import open_store
    ap = argparse.ArgumentParser(prog="python -m agentic_reporting.agents.report.reviews",
                                 description="List or export what reviewers did at the gate.")
    ap.add_argument("cmd", choices=["list", "export"])
    ap.add_argument("--store", help="state store URL (default: $STATE_STORE, else local SQLite)")
    ap.add_argument("--out", help="with export: the JSONL file to write")
    args = ap.parse_args(argv)
    store = open_store(args.store)
    if args.cmd == "export":
        if not args.out:
            ap.error("export needs --out <file.jsonl>")
        print(f"wrote {export(store, args.out)} section rows to {args.out}")
        return 0
    recs = all_reviews(store)
    for r in recs:
        secs = r.get("sections") or []
        print(f"{r.get('report_month') or '?':<8} {r['skill']:<28} {r['decision']:<9} "
              f"by {r['reviewer']:<12} {sum(s['edited'] for s in secs)} of {len(secs)} edited  "
              f"{r['thread']}")
    print(f"{len(recs)} reviewed reports")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
