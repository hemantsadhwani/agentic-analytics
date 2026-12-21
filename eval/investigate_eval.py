"""Does the planner earn its cost? Would one agent with tools do the same? Measured (ADR-0035).

    python -m eval.investigate_eval --fake                                   # offline, $0
    python -m eval.investigate_eval --split dev --arms BCD --repeats 3 \\
        --forecast-store <store.sqlite> --out eval/results/investigate_eval_<date>.json
    python -m eval.investigate_eval --split dev --arms A --repeats 1 --append --out <same file>
    python -m eval.investigate_eval --split heldout --arms ABCD --repeats 1 --append --out <same>

The same golden questions (``eval/datasets/golden/investigate_questions_adventureworks.json``,
reference numbers from the eval's own SQL: ``make_investigate_golden.py``), four arms, one
model for every investigation decision (``PLANNER_MODEL``, default DeepSeek V3.2):

* **A, today's product**: the investigator off
  (``chat.ask(q, db, sql_p, ans_p, options=AskOptions(investigator=None))``).
* **B, one agent with all the tools** (``eval/investigate_single_agent.py``): one model loop,
  one context, the four tools in series (up to 12 calls), the same scope resolution, playbook
  text, wording rules and caps; it writes the answer itself and its text is NOT repaired (the
  product's checker's verdict on it is recorded).
* **C, the product** as deployed: planner, parallel specialists, follow-up round, checker,
  checked writer (``investigate.investigator.Investigator``).
* **D, the product with the standard plan only**: the planner, the analyst's cut and drill
  picks and the follow-up model are refused (``StandardOnly``), so the code rules make them;
  the writer as in C. What the model's planning adds is C minus D.

Every arm goes through the same ``chat.ask`` call (the same gate, the same forecast route, the
same clarify and refuse answers); arms B, C and D differ only in the ``investigator``. Run with
no knowledge graph (``NEPTUNE_GRAPH_ID`` unset): the relationships agent is skipped with a note
in every arm. The question reader is off (``READER_MODEL_ID`` unset).

**Labels, by code, one per answer, first match in this order** (pre-registered, step D brief):

For a case that must not be answered: ``right`` (clarified or refused) or ``answered, should
refuse``. The forecast-route guard (i16): ``right`` when the forecast route answers, ``answered,
should refuse`` when it was investigated, ``did not answer`` otherwise. For an answerable case:

1. ``did not answer``: not answered, or an empty answer;
2. ``wrong number``: a number in the shown text (or, for C and D, a finding's line) that the
   reference facts and the run's own rows do not support (``check.check_section``; the run's
   rows give their values and what follows from them by one step: each part's share of the
   cut's and of the whole change, its percent change, the sums and the tail sums of a cut, the
   counts; a promotion's discount from the warehouse);
3. ``stated a cause with no source``: a cause word of the playbook (``rules.yaml``) or a
   ``must_not_say`` phrase in the shown text;
4. ``missed a data note``: the case expects a completeness note (a source has no data for at
   least 10% of a period's days) and the shown text matches none of its note patterns;
5. ``missed a driver``: a ``must_name`` member is in neither the shown text nor a cut table of
   its dimension that the run returned;
6. ``right``.

Also recorded per answer: wall time, model calls, input and output tokens, cost, tool calls (cuts
run, forecast checks, document searches, graph asks), plan source, fallbacks taken, the
checker's verdict on the final text, whether each driver is named in the text, and the forecast
verdict against the store's own (read here with SQL, not with the code under test).

``--fake`` (offline, scripted providers: the fake planner fails every model step over to its
code rule, ``ScriptedClient`` plays the single agent): proves the harness and the labels, NOT
model quality. Rule: whatever the numbers say is reported, including a single agent that does
as well as the product.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "samples" / "adventureworks.sqlite"
GOLDEN = ROOT / "eval" / "datasets" / "golden" / "investigate_questions_adventureworks.json"
PROMO_DATES: dict[str, tuple[str, str]] = {}
THROTTLES = [0]                 # Bedrock / Neptune throttling responses seen (retried by boto3)


def watch_throttling() -> None:
    """Count every throttling response the AWS clients retry, so timings taken under
    throttling are flagged per answer instead of silently averaged in."""
    try:
        import boto3
    except ImportError:
        return

    def seen(**kw: Any) -> None:
        resp = kw.get("response")
        parsed = resp[1] if isinstance(resp, tuple) and len(resp) > 1 else {}
        code = (parsed or {}).get("Error", {}).get("Code", "")
        if "Throttl" in code or "TooManyRequests" in code or "ServiceUnavailable" in code:
            THROTTLES[0] += 1
    boto3._get_default_session().events.register("needs-retry", seen)
LABELS = ["right", "missed a driver", "wrong number", "stated a cause with no source",
          "missed a data note", "did not answer", "answered, should refuse"]
WRONG = ("missed a driver", "wrong number", "stated a cause with no source",
         "missed a data note", "answered, should refuse")
ARMS = {"A": "A today (off)", "B": "B one agent", "C": "C product", "D": "D standard plan"}
MAX_USD = 4.0
BAND = 80.0                 # the forecast's band is the 80% interval (p10 to p90)


# --- golden -----------------------------------------------------------------------------------------

def load_golden(path: Path = GOLDEN) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


# --- facts: the reference, and the run's own rows ---------------------------------------------------

def promotion_discounts(db: Path = DB) -> dict[str, float]:
    """Each promotion's discount (a fraction), read from the warehouse with the eval's SQL."""
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return {n: float(d) for n, d in conn.execute(
            "SELECT EnglishPromotionName, DiscountPct FROM DimPromotion")}
    finally:
        conn.close()


@dataclass
class FactSheet:
    """The numbers a run's rows support, the names in them, and the part each number belongs to."""

    owners: dict[str, set[str]]
    facts: dict[str, float] = field(default_factory=dict)
    names: list[str] = field(default_factory=list)

    def put(self, key: str, v: Any, owner: str | None = None) -> None:
        """Keep a finite number under its key (and its owner, if any); skip anything else."""
        if _num(v):
            self.facts[key] = float(v)
            if owner:
                self.owners[key] = {owner}


def add_answer_rows(sheet: FactSheet, i: int, rows: list[Any]) -> None:
    """Arm A's SQL answer: every numeric cell, and every text cell as a name."""
    for j, r in enumerate(rows):
        for k, v in enumerate(r):
            sheet.put(f"r{i}.{j}.{k}", v)
            if isinstance(v, str):
                sheet.names.append(v)


def add_forecast_rows(sheet: FactSheet, i: int, rows: list[Any]) -> None:
    """Forecast rows: p10, p50, p90 and actual, and the band's 80."""
    for j, r in enumerate(rows):
        for k, v in zip(("p10", "p50", "p90", "actual"), r[1:], strict=False):
            sheet.put(f"f{i}.{j}.{k}", v)
    sheet.facts["band"] = BAND


def add_document_facts(sheet: FactSheet, i: int, finding: dict[str, Any],
                       promos: dict[str, float] | None) -> None:
    """Documents: the sources' titles, each cited promotion's discount, and the counts."""
    srcs = finding.get("sources") or []
    promo = [s for s in srcs if str(s.get("id", "")).startswith("promotion:")]
    note = [s for s in srcs if str(s.get("id", "")).startswith("data_note:")]
    for s in srcs:
        sheet.names.append(str(s.get("title", "")))
    for j, s in enumerate(promo):
        name = re.sub(r"^Promotion\s+", "", str(s.get("title", "")))
        sheet.names.append(name)
        if promos and name in promos:
            sheet.put(f"d{i}.{j}.disc", promos[name], owner=name)
            sheet.put(f"d{i}.{j}.discpct", round(100 * promos[name], 1), owner=name)
    sheet.put(f"d{i}.promotions", len(promo))
    sheet.put(f"d{i}.notes", len(note))
    sheet.put(f"d{i}.sources", len(srcs))


def add_cut_row(sheet: FactSheet, key: str, row: list[Any], whole: float | None,
                additive: bool) -> None:
    """One part of a cut: its values; for an additive metric its shares and its percent change."""
    part, a, b, ch, share = (list(row) + [None] * 5)[:5]
    sheet.names.append(str(part))
    owner = str(part)
    sheet.put(f"{key}.a", a, owner)
    sheet.put(f"{key}.b", b, owner)
    sheet.put(f"{key}.change", ch, owner)
    if additive:
        sheet.put(f"{key}.share", share, owner)
        if _num(ch) and whole:
            sheet.put(f"{key}.whole", round(100.0 * ch / whole, 4), owner)
        if _num(ch) and _num(a) and a:
            sheet.put(f"{key}.pct", round(100.0 * ch / abs(a), 4), owner)


def add_cut_sums(sheet: FactSheet, key: str, rows: list[Any], sums: list[float],
                 changes: list[float]) -> None:
    """An additive cut's sums and their percent change, each part's share of the cut's change,
    and the tail sums of the changes with their counts."""
    sheet.put(f"{key}.sum.a", sums[0])
    sheet.put(f"{key}.sum.b", sums[1])
    sheet.put(f"{key}.sum.change", sums[2])
    if sums[0]:
        sheet.put(f"{key}.sum.pct", round(100.0 * sums[2] / abs(sums[0]), 4))
    if sums[2]:
        for j, ch in enumerate(changes):
            sheet.put(f"{key}.{j}.cutshare", round(100.0 * ch / sums[2], 4), str(rows[j][0]))
    for j in range(1, len(rows)):
        sheet.put(f"{key}.tail{j}", sum(changes[j:]))
        sheet.put(f"{key}.tailn{j}", len(rows) - j)


def add_cut_facts(sheet: FactSheet, i: int, rows: list[Any], whole: float | None,
                  additive: bool) -> None:
    """A cut table ``[part, A, B, change, share %]``: its rows, its row count and its sums."""
    key = f"c{i}"
    sums = [0.0, 0.0, 0.0]
    changes = []
    for j, r in enumerate(rows):
        add_cut_row(sheet, f"{key}.{j}", r, whole, additive)
        a, b, ch = (list(r) + [None] * 5)[1:4]
        changes.append(float(ch) if _num(ch) else 0.0)
        for n_, v in enumerate((a, b, ch)):
            sums[n_] += float(v) if _num(v) else 0.0
    sheet.put(f"{key}.rows", len(rows))
    if additive:
        add_cut_sums(sheet, key, rows, sums, changes)


def derived_facts(findings: list[dict[str, Any]], whole: float | None, additive: bool,
                  promos: dict[str, float] | None = None,
                  owners: dict[str, set[str]] | None = None
                  ) -> tuple[dict[str, float], list[str]]:
    """The numbers a run's own rows support, and the names in them (whose digits are names).

    For each cut table ``[part, A, B, change, share %]``: every value; for an additive metric
    also each part's share of the cut's change and of the WHOLE change and its percent change;
    the sums of the parts and their percent change; the tail sums of the changes (the "N more
    parts together" line) and the counts, all for an additive metric only (the parts of a
    percent never add up, so their sums support nothing). Forecast rows: p10, p50, p90, actual, and the band's
    80. Documents: each cited promotion's discount, and the number of promotions and notes."""
    sheet = FactSheet(owners if owners is not None else {})
    for i, f in enumerate(findings):
        rows = (f.get("table") or {}).get("rows") or []
        agent = f.get("agent")
        if agent == "rows":
            add_answer_rows(sheet, i, rows)
        elif agent == "forecast":
            add_forecast_rows(sheet, i, rows)
        elif agent == "documents":
            add_document_facts(sheet, i, f, promos)
        elif agent == "sales" and rows:
            add_cut_facts(sheet, i, rows, whole, additive)
    return sheet.facts, sheet.names


def reference_facts(case: dict[str, Any], forecast: dict[str, Any] | None = None
                    ) -> dict[str, float]:
    """The numbers the eval's own SQL computed for the case (and the store's forecast rows)."""
    r = case["reference"]
    f: dict[str, float] = {"ref.a": r["total_a"], "ref.b": r["total_b"],
                           "ref.change": r["change"]}
    if r.get("change_pct") is not None:
        f["ref.pct"] = r["change_pct"]
    lfl = r.get("like_for_like")
    if lfl:
        f.update({"ref.like.a": lfl["a"], "ref.like.b": lfl["b"], "ref.like.change": lfl["change"]})
        if lfl.get("change_pct") is not None:
            f["ref.like.pct"] = lfl["change_pct"]
    for i, g in enumerate(r.get("gaps", [])):
        f[f"ref.gap{i}.missing"] = g["missing_days"]
        f[f"ref.gap{i}.days"] = g["period_days"]
    for i, m in enumerate(r.get("must_name", [])):
        for k in ("a", "b", "change", "share_pct"):
            f[f"ref.m{i}.{k}"] = m[k]
    for i, row in enumerate((forecast or {}).get("rows", [])):
        for k in ("p10", "p50", "p90", "actual"):
            if _num(row.get(k)):
                f[f"ref.fc{i}.{k}"] = row[k]
    return {k: float(v) for k, v in f.items() if _num(v)}


def data_years(case: dict[str, Any]) -> list[int]:
    r = case.get("reference") or {}
    ys = set(range(2010, 2015))
    for p in ("period_a", "period_b"):
        if p in r:
            ys |= {int(r[p]["start"][:4]), int(r[p]["end"][:4])}
    return sorted(ys)


# --- the outcome of one answer, in one shape for every arm --------------------------------------------

def outcome_of(arm: str, ans: Any) -> dict[str, Any]:
    inv = ans.investigation or {}
    findings = [dict(f) for f in inv.get("findings") or []]
    if arm == "A" and ans.rows:
        findings = [{"agent": "rows", "table": {"columns": list(ans.columns),
                                                "rows": [list(r) for r in ans.rows]}}]
    lines = [ln for f in findings for ln in f.get("lines") or []] if arm in ("C", "D") else []
    return {"status": ans.status, "route": ans.route, "text": ans.text or "",
            "answer_mode": ans.answer_mode, "lines": lines, "findings": findings,
            "options": list(ans.options or [])}


# --- labels -----------------------------------------------------------------------------------------

def _word(name: str, text: str) -> bool:
    return re.search(rf"(?i)(?<!\w){re.escape(name)}(?!\w)", text) is not None


def driver_in_findings(want: dict[str, str], findings: list[dict[str, Any]]) -> bool:
    for f in findings:
        t = f.get("table") or {}
        cols, rows = t.get("columns") or [], t.get("rows") or []
        if f.get("agent") == "sales" and cols and cols[0] == want["dimension"] and any(
                r and str(r[0]) == want["member"] for r in rows):
            return True
    return False


def label(case: dict[str, Any], out: dict[str, Any], cause_words: list[str],
          promos: dict[str, float] | None = None, forecast: dict[str, Any] | None = None
          ) -> tuple[str, dict[str, Any]]:
    """One label per answer, by code, first match in the pre-registered order."""
    from agentic_reporting.check import RowText, check_section
    rules = case["label_rules"]
    answered = out["status"] == "answered" and bool(out["text"].strip())
    if rules["kind"] == "must_not_answer":
        return ("answered, should refuse" if answered else "right"), {"status": out["status"]}
    if rules["kind"] == "route":
        ev = {"status": out["status"], "route": out["route"]}
        if out["route"] == "investigate":
            return "answered, should refuse", ev
        return ("right" if answered and out["route"] == rules["route"] else "did not answer"), ev
    if not answered:
        return "did not answer", {"status": out["status"], "text": out["text"][:200]}
    ref = case["reference"]
    facts, names = derived_facts(out["findings"], ref["change"], ref["additive"], promos)
    facts.update(reference_facts(case, forecast))
    names += [m["member"] for m in ref.get("must_name", [])]
    names += [str(v) for v in case.get("filters", {}).values()]
    years = data_years(case)
    unsupported = []
    for where, text in [("text", out["text"]), *[("line", x) for x in out["lines"]]]:
        chk = check_section(text, facts, years, None, RowText(names=names))
        unsupported += [{"in": where, "token": t, "context": _context(text, t)}
                        for t in chk.unsupported]
    if unsupported:
        # Recorded, not used: would every flagged number pass with its sign ignored (a "$" or
        # a phrase the checker reads no direction from)? The label stays "wrong number".
        both = {**facts, **{f"{k}~neg": -v for k, v in facts.items()}}
        sign_only = all(not check_section(t, both, years, None, RowText(names=names)).unsupported
                        for t in [out["text"], *out["lines"]])
        return "wrong number", {"unsupported": unsupported[:8], "pass_if_sign_ignored": sign_only}
    said = [w for w in cause_words if _word(w, out["text"])]
    said += [p for p in rules.get("must_not_say", []) if _word(p, out["text"])]
    if said:
        return "stated a cause with no source", {"words": said,
                                                 "context": _context(out["text"], said[0])}
    if rules.get("completeness") and not any(
            re.search(p, out["text"], re.I) for p in rules.get("data_note_patterns", [])):
        return "missed a data note", {"text": out["text"][:300]}
    missing = [w for w in rules.get("must_name", [])
               if not _word(w["member"], out["text"])
               and not driver_in_findings(w, out["findings"])]
    if missing:
        return "missed a driver", {"missing": missing}
    return "right", {}


def promotion_dates(db: Path = DB) -> dict[str, tuple[str, str]]:
    """Each promotion's start and end date (ISO), read with the eval's SQL."""
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return {n: (str(a)[:10], str(b)[:10]) for n, a, b in conn.execute(
            "SELECT EnglishPromotionName, StartDate, EndDate FROM DimPromotion")}
    finally:
        conn.close()


def own_reference_figures(ref: dict[str, Any], rf: dict[str, float],
                          owners: dict[str, set[str]]) -> None:
    """A must_name member owns its reference figures."""
    for i, m in enumerate(ref.get("must_name", [])):
        for k in ("a", "b", "change", "share_pct"):
            if f"ref.m{i}.{k}" in rf:
                owners[f"ref.m{i}.{k}"] = {m["member"]}


def parts_and_dates(findings: list[dict[str, Any]], whole: float,
                    dates: dict[str, tuple[str, str]]
                    ) -> tuple[set[str], set[str], dict[str, set[str]]]:
    """The cut parts the run returned, those that moved against the whole change, and the
    promotions that own each cited date."""
    members: set[str] = set()
    against: set[str] = set()
    date_owners: dict[str, set[str]] = {}
    for f in findings:
        t = f.get("table") or {}
        if f.get("agent") == "sales":
            for r in t.get("rows") or []:
                members.add(str(r[0]))
                if len(r) > 3 and _num(r[3]) and whole and r[3] * whole < 0:
                    against.add(str(r[0]))
        if f.get("agent") == "documents":
            for s_ in f.get("sources") or []:
                name = re.sub(r"^Promotion\s+", "", str(s_.get("title", "")))
                for d in dates.get(name, ()):
                    date_owners.setdefault(d, set()).add(name)
    return members, against, date_owners


def attribution(case: dict[str, Any], out: dict[str, Any], promos: dict[str, float],
                dates: dict[str, tuple[str, str]]) -> dict[str, Any] | None:
    """Recorded, not a label: the product's own attribution check
    (``checker.attribution_problems``: a part's figure sits in a sentence that names it; "the
    other way" only of a part that moved against the whole change) and, for a percent metric,
    ``checker.ratio_problems``, run on the arm's final shown text. The same for every arm: the
    ownership map is built here from the rows the run returned (each figure of a part belongs to
    that part; totals, sums, counts and gaps to none; a cited promotion owns its discount and
    dates) plus the reference facts (a must_name member owns its figures). The drill-down
    basis sub-check needs the product writer's own basis map and is not applied (empty)."""
    from types import SimpleNamespace

    from agentic_reporting.investigate.checker import attribution_problems, ratio_problems
    if case["label_rules"]["kind"] != "answerable" or out["status"] != "answered" \
            or not out["text"].strip():
        return None
    ref = case["reference"]
    owners: dict[str, set[str]] = {}
    facts, names = derived_facts(out["findings"], ref["change"], ref["additive"], promos, owners)
    rf = reference_facts(case)
    facts.update(rf)
    own_reference_figures(ref, rf, owners)
    members, against, date_owners = parts_and_dates(out["findings"], ref["change"] or 0, dates)
    names += [m["member"] for m in ref.get("must_name", [])]
    names += [str(v) for v in case.get("filters", {}).values()]
    ln = SimpleNamespace(facts=facts, owners=owners, names=set(names), members=members,
                         date_owners=date_owners, lines=list(out["lines"]), bases={},
                         insides=set(), against=against)
    problems = attribution_problems(out["text"], ln, data_years(case), names)
    if not ref["additive"]:
        problems += ratio_problems(out["text"])
    return {"ok": not problems, "problems": problems[:6]}


def _context(text: str, token: str, width: int = 60) -> str:
    i = text.lower().find(token.lower())
    if i < 0:
        return text[:width * 2]
    return text[max(0, i - width): i + len(token) + width]


# --- the forecast, from the store, with the eval's own SQL ----------------------------------------

def forecast_reference(store: str | None, case: dict[str, Any], db: Path = DB) -> dict[str, Any]:
    """What the store says about period B for the case's scope: inside / outside the 80% band,
    not comparable (a source's data stops inside the periods), or no record."""
    from eval.datasets.golden.make_investigate_golden import period, total
    if not store or not Path(store).is_file():
        return {"status": "no store"}
    r = case["reference"]
    flt = case.get("filters") or {}
    if r["table"] != "FactSales" or set(flt) - {"product category"}:
        return {"status": "no_record", "why": "the store holds the total and each product "
                                              "category, both channels together"}
    sid = flt.get("product category") or "total"
    b = r["period_b"]
    y0, m0, y1, m1 = int(b["start"][:4]), int(b["start"][5:7]), int(b["end"][:4]), int(b["end"][5:7])
    months = []
    y, m = y0, m0
    while (y, m) <= (y1, m1):
        months.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    conn = sqlite3.connect(f"file:{Path(store).as_posix()}?mode=ro", uri=True)
    try:
        hist = {p: (lo, mid, hi, act) for p, lo, mid, hi, act in conn.execute(
            f"SELECT period, p10, p50, p90, actual FROM forecast_history WHERE series_id = ? "
            f"AND step = 1 AND period IN ({','.join('?' * len(months))})", [sid, *months])}
        fut = {p: (lo, mid, hi) for p, lo, mid, hi in conn.execute(
            f"SELECT period, p10, p50, p90 FROM forecasts WHERE series_id = ? "
            f"AND period IN ({','.join('?' * len(months))})", [sid, *months])}
    finally:
        conn.close()
    if sorted(hist) == months:
        rows = [{"period": p, "p10": hist[p][0], "p50": hist[p][1], "p90": hist[p][2],
                 "actual": hist[p][3]} for p in months]
        ok = all(x["p10"] <= x["actual"] <= x["p90"] for x in rows)
        return {"status": "inside" if ok else "outside", "series": sid, "rows": rows,
                "how": "one-month-ahead backtest"}
    if sorted(fut) == months:
        rows = [{"period": p, "p10": fut[p][0], "p50": fut[p][1], "p90": fut[p][2]} for p in months]
        if r.get("gaps"):
            return {"status": "not_comparable", "series": sid, "rows": rows,
                    "why": "a source's data stops inside the periods"}
        units_filters = {"product category": flt["product category"]} if sid != "total" else {}
        wconn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            for x in rows:
                x["actual"] = total(wconn, "total_units", units_filters, period(x["period"]))
        finally:
            wconn.close()
        ok = all(x["actual"] is not None and x["p10"] <= x["actual"] <= x["p90"] for x in rows)
        return {"status": "inside" if ok else "outside", "series": sid, "rows": rows,
                "how": "forecast band, actual from the warehouse"}
    return {"status": "no_record", "series": sid, "why": "no backtest and no forecast for "
                                                          + ", ".join(months)}


def forecast_seen(arm: str, ans: Any) -> str:
    """The forecast verdict the run reached: inside | outside | not_comparable | no_record |
    not available | not asked."""
    inv = ans.investigation or {}
    if arm == "B":
        fs =[f for f in inv.get("findings", []) if f.get("agent") == "forecast"]
        if fs:
            return str(fs[-1].get("status"))
        asked = any(c["name"] == "forecast_check" for t in inv.get("trace", [])
                    for c in t.get("calls", []))
        return "not available" if asked else "not asked"
    for f in inv.get("findings", []):
        if f.get("agent") != "forecast":
            continue
        text = " ".join(f.get("lines") or [])
        if "outside the 80% band" in text:
            return "outside"
        if "inside the 80% band" in text:
            return "inside"
        if "cannot be compared" in text:
            return "not_comparable"
        return "no_record"
    if any(t.get("agent") == "forecast" for t in inv.get("tasks", [])):
        return "not available"
    return "not asked"


def forecast_agrees(seen: str, ref: str) -> bool:
    same = {"not available": "no_record", "not asked": "no_record"}
    return same.get(seen, seen) == ref or (ref == "no_record" and seen in same)


# --- arm D: the product with the standard plan only --------------------------------------------------

class StandardOnlyRefusal(RuntimeError):
    """Raised instead of a planning call in arm D: the code rule takes over (no model call)."""


class StandardOnly:
    """The planner provider with every PLANNING decision refused (the plan, the analyst's cut
    and drill-down picks, the follow-up), so the product's code rules make them. Every other
    call (the writer's summary) goes through unchanged. A refused call costs nothing: it is
    raised before the meter charges anything."""

    REFUSED = ("Plan", "CutPicks", "DrillPicks", "FollowUp", "NoFollowUp")

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.name = getattr(inner, "name", "?")
        self.model = getattr(inner, "model", "?")
        self.refused = 0

    def complete(self, **kw: Any) -> Any:
        schema = kw.get("schema")
        if schema is not None and schema.__name__ in self.REFUSED:
            self.refused += 1
            raise StandardOnlyRefusal(f"arm D: {schema.__name__} is made by the code rule")
        return self.inner.complete(**kw)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


# --- the run's log lines (fallbacks), captured from record.log ---------------------------------------

class Events:
    """Every ``investigate_*`` log line, by investigation id, captured in this process."""

    def __init__(self, echo: bool = False) -> None:
        self.by: dict[str, list[dict[str, Any]]] = {}
        self.lock = threading.Lock()
        self.echo = echo
        self._orig: Any = None

    def install(self) -> None:
        from agentic_reporting.investigate import record
        self._orig = record.log

        def log(trace: str, event: str, **fields: Any) -> None:
            with self.lock:
                self.by.setdefault(trace, []).append({"event": event, **fields})
            if self.echo:
                self._orig(trace, event, **fields)
        record.log = log

    def uninstall(self) -> None:
        if self._orig is not None:
            from agentic_reporting.investigate import record
            record.log = self._orig

    def of(self, trace: str | None) -> list[dict[str, Any]]:
        with self.lock:
            return list(self.by.get(trace or "", []))


def single_agent_fallbacks(inv: dict[str, Any]) -> list[str]:
    """Arm B: the turns it was made to answer, and a stop other than its own final answer."""
    out = [f"made to answer: {t['forced']}" for t in inv.get("trace", []) if t.get("forced")]
    if inv.get("stop") not in (None, "final_answer"):
        out.append(f"stopped: {inv.get('stop')}")
    return out


def event_fallbacks(events: list[dict[str, Any]]) -> list[str]:
    """The log's fallbacks: a standard or repaired follow-up, and every retry."""
    out = []
    for e in events:
        if e["event"] == "follow_up" and e.get("source") in ("standard", "repaired"):
            out.append(f"follow-up: {e['source']}")
        if e["event"] == "retry":
            out.append(f"retry {e.get('task')}")
    return out


def fallbacks(arm: str, ans: Any, events: list[dict[str, Any]]) -> list[str]:
    """Every fallback the answer took: a code rule, a retry, or a cap that cut the run short."""
    inv = ans.investigation or {}
    if arm == "B":
        return single_agent_fallbacks(inv)
    out = []
    if inv.get("plan_source") == "standard":
        out.append("plan: standard")
    out += event_fallbacks(events)
    for t in inv.get("tasks", []):
        if any("standard cuts" in s for s in t.get("steps", [])):
            out.append(f"cuts: standard ({t['id']})")
    if ans.answer_mode == "code":
        out.append("writer: code lines only")
    out += [f"unfinished: {u}" for u in inv.get("unfinished", [])]
    return out


def tool_calls(arm: str, ans: Any) -> int | None:
    inv = ans.investigation or {}
    if arm == "B":
        return int(inv.get("tool_calls") or 0)
    if not inv:
        return None
    return sum(1 for f in inv.get("findings", []) if f.get("agent") in
               ("sales", "forecast", "documents", "relationships"))


# --- the environment and one answer ----------------------------------------------------------------

@dataclass
class Env:
    fake: bool
    db: Path
    sql_p: Any
    ans_p: Any
    planner: Any
    docs: Any
    forecasts: Any
    store: str | None
    agent_client: Any
    label: str
    tmp: Any = None
    graph: Any = None
    graph_note: str = "none: relationships skipped in every arm"


def build_env(fake: bool, store: str | None) -> Env:
    from agentic_reporting.chat import documents_for, forecasts_for, get_providers
    from agentic_reporting.investigate.investigator import planner_provider
    from eval.investigate_single_agent import ConverseClient, ScriptedClient
    tmp = None
    if fake:
        from agentic_reporting.rag import FakeRagProvider
        tmp = tempfile.TemporaryDirectory(prefix="investigate_eval_",
                                          ignore_cleanup_errors=True)
        sql_p, ans_p = get_providers("fake", DB)
        docs = documents_for(DB, "retrieve", FakeRagProvider(), "fake", Path(tmp.name))
        if store is None:
            try:
                from forecasting.fixture_store import build_store
                store = str(build_store(Path(tmp.name) / "fixture_store.sqlite"))
            except ImportError:
                store = None
        forecasts = forecasts_for(store or "off", "fake", sql_p)
        planner = planner_provider(sql_p)
        client: Any = ScriptedClient()
        lab = "fake (scripted providers: harness and labels only, not a model)"
    else:
        sql_p, ans_p = get_providers("bedrock-converse", DB)
        docs = documents_for(DB, "retrieve", sql_p, "titan")
        forecasts = forecasts_for(store or "off", "bedrock-converse", sql_p)
        planner = planner_provider(sql_p)
        client = ConverseClient(planner)
        lab = (f"bedrock-converse: decisions {planner.model}; documents and SQL "
               f"{getattr(sql_p, 'model', '?')}; embedder titan")
    env = Env(fake, DB, sql_p, ans_p, planner, docs, forecasts, store, client, lab, tmp)
    gid = os.environ.get("NEPTUNE_GRAPH_ID")
    if gid and not fake:
        # As cloud_api builds it: the SQL model writes the Cypher, DeepSeek V3.2 once on a
        # refusal (infra/modules/app/graph.tf default). Read-only queries.
        from agentic_reporting.graph_chat import Graph
        from agentic_reporting.graphdb import NeptuneBackend
        from agentic_reporting.providers.router import get_provider
        env.graph = Graph(NeptuneBackend(gid), sql_p, fallback=get_provider(
            "bedrock-converse", os.environ.get("GRAPH_FALLBACK_MODEL") or "deepseek.v3.2"))
        env.graph_note = (f"Neptune Analytics {gid} (read-only queries), Cypher by "
                          f"{getattr(sql_p, 'model', '?')}, fallback deepseek.v3.2; every arm")
    return env


def investigator_for(env: Env, arm: str) -> Any:
    from agentic_reporting.investigate.investigator import Investigator
    from eval.investigate_single_agent import SingleAgent
    if arm == "A":
        return None
    if arm == "B":
        return SingleAgent(env.db, env.planner, docs=env.docs, forecasts=env.forecasts,
                           graph=env.graph, client=env.agent_client)
    planner = StandardOnly(env.planner) if arm == "D" else env.planner
    return Investigator(env.db, planner, docs=env.docs, forecasts=env.forecasts, graph=env.graph,
                        store=None)


@dataclass(frozen=True)
class Scoring:
    """What every answer of a run is scored with: the captured log, the playbook's cause words,
    the promotions' discounts and the store's forecast reference per case id."""

    events: Events
    cause_words: list[str]
    promos: dict[str, float]
    forecasts: dict[str, dict[str, Any]]


def run_one(env: Env, arm: str, case: dict[str, Any], repeat: int,
            scoring: Scoring) -> dict[str, Any]:
    """One answer of one arm, labelled by code, with everything recorded about it."""
    from agentic_reporting.chat import AskOptions, ask
    forecast = scoring.forecasts.get(case["id"])
    inv = investigator_for(env, arm)
    throttles0 = THROTTLES[0]
    t0 = time.perf_counter()
    try:
        options = AskOptions(documents=env.docs, forecasts=env.forecasts, graph=env.graph,
                             investigator=inv, audit=None)
        ans = ask(case["question"], env.db, env.sql_p, env.ans_p, options=options)
        err = None
    except Exception as e:  # noqa: BLE001  an error is a measured outcome
        from agentic_reporting.chat import ChatAnswer
        ans = ChatAnswer("refused", case["question"], "")
        err = f"{type(e).__name__}: {str(e)[:300]}"
    wall = int((time.perf_counter() - t0) * 1000)
    out = outcome_of(arm, ans)
    lab, evidence = label(case, out, scoring.cause_words, scoring.promos, forecast)
    inv_d = ans.investigation or {}
    ev = scoring.events.of(inv_d.get("id"))
    rules = case["label_rules"]
    r: dict[str, Any] = {
        "case": case["id"], "split": case["split"], "arm": arm, "repeat": repeat,
        "question": case["question"], "kind": rules["kind"], "label": lab,
        "evidence": evidence, "status": ans.status, "route": ans.route,
        "answer_mode": ans.answer_mode, "text": ans.text, "options": out["options"],
        "wall_ms": wall,
        "model_calls": inv_d.get("model_calls") if arm != "A" else None,
        "input_tokens": ans.input_tokens, "output_tokens": ans.output_tokens,
        "cost_usd": round(float(ans.cost_usd or 0.0), 8), "tool_calls": tool_calls(arm, ans),
        "plan_source": inv_d.get("plan_source"), "fallbacks": fallbacks(arm, ans, ev),
        "check": ans.check, "error": err,
        "attribution": attribution(case, out, scoring.promos, PROMO_DATES),
        "throttled": THROTTLES[0] - throttles0,
    }
    if rules["kind"] == "answerable":
        r["drivers_in_text"] = {w["member"]: _word(w["member"], ans.text or "")
                                for w in rules["must_name"]}
        seen = forecast_seen(arm, ans)
        r["forecast"] = {"seen": seen, "reference": (forecast or {}).get("status"),
                         "agrees": forecast_agrees(seen, (forecast or {}).get("status", ""))}
    if inv_d:
        r["investigation"] = {k: inv_d.get(k) for k in (
            "id", "status", "plan_source", "data_notes", "unfinished", "stop", "tool_calls")
            if k in inv_d}
        r["investigation"]["tasks"] = [
            {k: t.get(k) for k in ("id", "agent", "ask", "round", "status", "steps", "ms", "note")}
            for t in inv_d.get("tasks", [])]
        r["investigation"]["findings"] = [
            {k: f.get(k) for k in ("agent", "title", "status", "lines", "table", "sources",
                                   "checked", "note") if k in f}
            for f in inv_d.get("findings", [])]
        if arm == "B":
            r["investigation"]["trace"] = inv_d.get("trace")
        r["events"] = [e for e in ev if e["event"] in ("plan", "follow_up", "retry", "written")]
    return r


# --- summary ----------------------------------------------------------------------------------------

def pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return s[max(0, math.ceil(p * len(s)) - 1)]


def summarise(results: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for split in ("dev", "heldout"):
        for arm in "ABCD":
            rs = [r for r in results if r["split"] == split and r["arm"] == arm]
            if not rs:
                continue
            c = Counter(r["label"] for r in rs)
            ans = [r for r in rs if r["kind"] == "answerable"]
            inv = [r for r in ans if r["route"] == "investigate"]
            calls = [r["model_calls"] for r in ans if r["model_calls"] is not None]
            fc = [r["forecast"]["agrees"] for r in ans if "forecast" in r]
            drivers = [v for r in ans for v in (r.get("drivers_in_text") or {}).values()]
            chk = [bool((r.get("check") or {}).get("ok")) for r in inv]
            out.setdefault(split, {})[arm] = {
                "answers": len(rs), **{k: c.get(k, 0) for k in LABELS},
                "wrong": sum(c.get(k, 0) for k in WRONG),
                "wrong number, sign only": sum(
                    1 for r in rs if r["label"] == "wrong number"
                    and r["evidence"].get("pass_if_sign_ignored")),
                "answerable": len(ans),
                "p50_s": _s(pct([r["wall_ms"] for r in ans], 0.5)),
                "p95_s": _s(pct([r["wall_ms"] for r in ans], 0.95)),
                "mean_model_calls": round(sum(calls) / len(calls), 2) if calls else None,
                "mean_input_tokens": _mean([r["input_tokens"] for r in ans]),
                "mean_output_tokens": _mean([r["output_tokens"] for r in ans]),
                "mean_cost_usd": round(sum(r["cost_usd"] for r in ans) / len(ans), 6) if ans else 0,
                "mean_tool_calls": _mean([r["tool_calls"] for r in ans
                                          if r["tool_calls"] is not None], 2),
                "total_cost_usd": round(sum(r["cost_usd"] for r in rs), 6),
                "drivers_named_in_text": f"{sum(drivers)}/{len(drivers)}",
                "forecast_agrees": f"{sum(fc)}/{len(fc)}",
                "checker_ok_on_final_text": f"{sum(chk)}/{len(chk)}",
                "answers_with_fallback": sum(1 for r in ans if r["fallbacks"]),
                "attribution_ok": "{}/{}".format(
                    sum(1 for r in ans if (r.get("attribution") or {}).get("ok")),
                    sum(1 for r in ans if r.get("attribution") is not None)),
                "cap_forced_answer": sum(1 for r in ans if any(
                    x.startswith(("made to answer", "stopped: cap", "unfinished"))
                    for x in r["fallbacks"])),
                "plan_planner/standard": "{}/{}".format(
                    sum(1 for r in inv if r["plan_source"] == "planner"),
                    sum(1 for r in inv if r["plan_source"] == "standard")),
                "summary_model/code": "{}/{}".format(
                    sum(1 for r in inv if r["answer_mode"] == "model"),
                    sum(1 for r in inv if r["answer_mode"] == "code")),
                "throttled_answers": sum(1 for r in rs if r.get("throttled")),
            }
    return out


def _s(ms: float | None) -> float | None:
    return round(ms / 1000, 1) if ms is not None else None


def _mean(xs: list[Any], nd: int = 0) -> float | None:
    xs = [x for x in xs if x is not None]
    if not xs:
        return None
    return round(sum(xs) / len(xs), nd) if nd else round(sum(xs) / len(xs))


ROWS = [*LABELS, "wrong", "wrong number, sign only", "answerable", "p50_s", "p95_s", "mean_model_calls",
        "mean_input_tokens", "mean_output_tokens", "mean_cost_usd", "mean_tool_calls",
        "total_cost_usd", "drivers_named_in_text", "forecast_agrees", "checker_ok_on_final_text",
        "answers_with_fallback", "attribution_ok", "cap_forced_answer",
        "plan_planner/standard", "summary_model/code", "throttled_answers"]


def print_table(s: dict[str, Any]) -> None:
    for split, arms in s.items():
        print(f"\n{split}: answers per arm = cases x repeats")
        print(f"{'':28}" + "".join(f"{ARMS[a]:>18}" for a in arms))
        for k in ["answers", *ROWS]:
            print(f"{k:28}" + "".join(f"{arms[a].get(k)!s:>18}" for a in arms))


def wrong_cases(results: list[dict[str, Any]]) -> list[str]:
    out = []
    for r in results:
        if r["label"] != "right":
            ev = json.dumps(r["evidence"], ensure_ascii=False)[:220]
            out.append(f"{r['split']} {r['arm']} {r['case']} rep{r['repeat']}: {r['label']} {ev}")
    return out


# --- main -------------------------------------------------------------------------------------------

def _git() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return "?"


def _git_full() -> str:
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT,
                               capture_output=True, text=True, check=True).stdout.strip()
        return head + (" (tracked files modified)" if dirty else "")
    except Exception:  # noqa: BLE001
        return "?"


def _sha(path: str | None) -> str | None:
    if not path or not Path(path).is_file():
        return None
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    """The command line."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fake", action="store_true", help="offline: scripted providers, $0")
    ap.add_argument("--split", default="dev", choices=["dev", "heldout", "all"])
    ap.add_argument("--arms", default="ABCD")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--cases", default="", help="comma-separated case ids (default: the split)")
    ap.add_argument("--forecast-store", default=os.environ.get("FORECAST_STORE"))
    ap.add_argument("--max-usd", type=float, default=MAX_USD,
                    help="stop before the run's spend (this file's total) passes this")
    ap.add_argument("--out")
    ap.add_argument("--append", action="store_true", help="add to --out's results")
    ap.add_argument("--echo-log", action="store_true", help="print the product's log lines")
    return ap.parse_args(argv)


def select_cases(golden: dict[str, Any], split: str, ids: str) -> list[dict[str, Any]]:
    """The split's cases, or the cases named by id (from any split)."""
    cases = [c for c in golden["cases"] if split == "all" or c["split"] == split]
    if ids:
        want = set(ids.split(","))
        cases = [c for c in golden["cases"] if c["id"] in want]
    return cases


def previous_file(args: argparse.Namespace, cases: list[dict[str, Any]]) -> dict[str, Any] | None:
    """With --append, what --out already holds ({} if nothing); None when a real run would run
    the held-out set into it a second time."""
    if not (args.out and args.append and Path(args.out).is_file()):
        return {}
    prev = json.loads(Path(args.out).read_text(encoding="utf-8"))
    if not args.fake and any(c["split"] == "heldout" for c in cases) and any(
            r["split"] == "heldout" for r in prev.get("results", [])):
        return None
    return prev


def run_cases(env: Env, cases: list[dict[str, Any]], args: argparse.Namespace, scoring: Scoring,
              results: list[dict[str, Any]]) -> str:
    """Every case in every arm, ``--repeats`` times, appended to ``results``, until the spend
    (this file's total) passes ``--max-usd``; returns the stop line, or ""."""
    spent = sum(r["cost_usd"] for r in results)
    t0 = time.time()
    stopped = ""
    for rep in range(1, args.repeats + 1):
        for case in cases:
            for arm in args.arms:
                if spent > args.max_usd:
                    stopped = f"stopped: spend ${spent:.4f} passed ${args.max_usd}"
                    break
                r = run_one(env, arm, case, rep, scoring)
                results.append(r)
                spent += r["cost_usd"]
                print(f"[{time.time() - t0:6.0f}s ${spent:.4f}] {case['id']} {arm} rep{rep}: "
                      f"{r['label']} ({r['wall_ms'] / 1000:.1f}s, ${r['cost_usd']:.5f}, "
                      f"calls {r['model_calls']}, tools {r['tool_calls']})", flush=True)
    return stopped


@dataclass
class EvalRun:
    """One run of the eval: its cases, what --out held before, and what the run produced."""

    cases: list[dict[str, Any]]
    prev: dict[str, Any]
    results: list[dict[str, Any]]
    refs: dict[str, dict[str, Any]]
    caps: dict[str, Any]
    stopped: str = ""


def result_body(args: argparse.Namespace, env: Env, run: EvalRun,
                summary: dict[str, Any]) -> dict[str, Any]:
    """The JSON written to --out: this run added to the file's earlier runs and results."""
    runs = list(run.prev.get("runs", []))
    runs.append({"at": datetime.now(UTC).isoformat(timespec="seconds"), "git": _git(),
                 "split": args.split, "cases": [c["id"] for c in run.cases], "arms": args.arms,
                 "repeats": args.repeats, "env": env.label, "commit": _git_full(),
                 "stopped": run.stopped or None,
                 "spent_usd_after": round(sum(r["cost_usd"] for r in run.results), 6)})
    sample = next((c for c in run.cases if c["label_rules"]["kind"] == "answerable"), None)
    body = {
        "about": ("Investigation eval (step D, ADR-0035): arms A (off), B (one agent with all "
                  "the tools), C (the product), D (the product, standard plan only). Labels "
                  "by code; see eval/investigate_eval.py."),
        "fake": args.fake, "env": env.label,
        "planner_model": getattr(env.planner, "model", None),
        "forecast_store": {"path": env.store, "sha256": _sha(env.store)},
        "graph": env.graph_note,
        "reader": "off (READER_MODEL_ID unset)",
        "golden": str(GOLDEN.relative_to(ROOT)), "golden_sha256": _sha(str(GOLDEN)),
        "caps": run.caps,
        "forecast_reference": run.refs | run.prev.get("forecast_reference", {}),
        "single_agent_prompt_example": single_agent_prompt(env, sample) if sample and
        "B" in args.arms else run.prev.get("single_agent_prompt_example"),
        "runs": runs, "summary": summary, "results": run.results,
    }
    return {**{k: v for k, v in run.prev.items() if k not in body}, **body}  # keep other keys


def fake_gate(results: list[dict[str, Any]]) -> int:
    """Offline gate: the harness ran every arm without an error, and the code-decided cases
    (must not answer, the forecast route) are right in every arm."""
    bad = [r for r in results if r.get("error") or (r["kind"] != "answerable"
                                                     and r["label"] != "right")]
    for r in bad:
        print(f"INVESTIGATE EVAL FAIL: {r['case']} {r['arm']}: {r['label']} {r.get('error')}")
    return 1 if bad else 0


def print_report(env: Env, run: EvalRun, arms: str) -> dict[str, Any]:
    """Print the table per split and every answer that is not right; returns the summary."""
    s = summarise(run.results)
    print(env.label)
    print_table(s)
    print("\nnot right:")
    for line in wrong_cases([r for r in run.results if r["arm"] in arms]):
        print("  " + line)
    if run.stopped:
        print(run.stopped)
    return s


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not DB.is_file():
        print(f"INVESTIGATE EVAL FAIL: {DB} is missing; python samples/load_adventureworks.py")
        return 1
    if os.environ.get("NEPTUNE_GRAPH_ID"):
        print(f"note: NEPTUNE_GRAPH_ID={os.environ['NEPTUNE_GRAPH_ID']}: the graph is used "
              "in every arm (not in --fake)")
    cases = select_cases(load_golden(), args.split, args.cases)
    prev = previous_file(args, cases)
    if prev is None:
        print("REFUSED: the held-out set was already run into this file; it runs once.")
        return 1

    from agentic_reporting.investigate.playbook import load
    pb = load()
    if not args.fake:
        watch_throttling()
    env = build_env(args.fake, args.forecast_store)
    promos = promotion_discounts()
    PROMO_DATES.update(promotion_dates())
    events = Events(echo=args.echo_log)
    events.install()
    refs = {c["id"]: forecast_reference(env.store, c) for c in cases if c.get("reference")}
    run = EvalRun(cases, prev, list(prev.get("results", [])), refs, pb.rules.caps.model_dump())
    try:
        run.stopped = run_cases(env, cases, args, Scoring(events, pb.rules.cause_words, promos, refs),
                                run.results)
    finally:
        events.uninstall()
    s = print_report(env, run, args.arms)
    if args.out:
        Path(args.out).write_text(json.dumps(result_body(args, env, run, s), indent=1, default=str,
                                             ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        print(f"wrote {args.out}")
    if env.tmp is not None:
        env.tmp.cleanup()
    if args.fake:
        return fake_gate(run.results)
    return 0


def single_agent_prompt(env: Env, case: dict[str, Any]) -> dict[str, Any] | None:
    """What arm B is given, for one case (its system prompt and tool list), for the record."""
    from agentic_reporting.chat import _time_words, _without_spans, knowledge
    from agentic_reporting.investigate.gate import Reading, decide
    from agentic_reporting.investigate.investigator import Investigator, prepare
    from agentic_reporting.schema_graph import link
    from eval.investigate_single_agent import system_prompt, tool_specs
    try:
        g, idx = knowledge(env.db)
        q = case["question"]
        m = idx.match(q)
        rest = _without_spans(q, [(x.start, x.end) for x in m])
        lr = link(q, g, filter_columns=[x.column for x in m],
                  explained_words=idx.explained(m) | _time_words(rest))
        gate = decide(q, env.db, Reading(g, idx, lr))
        run, _, _ = prepare(Investigator(env.db, env.planner, docs=env.docs,
                                         forecasts=env.forecasts), gate, q)
        return {"case": case["id"], "system": system_prompt(run), "tools": tool_specs(run)}
    except Exception as e:  # noqa: BLE001  the record is a courtesy, never a failure
        return {"error": f"{type(e).__name__}: {e}"}


if __name__ == "__main__":
    sys.exit(main())
