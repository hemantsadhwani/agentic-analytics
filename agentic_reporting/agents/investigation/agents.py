"""The four specialist agents. Each runs one task and returns typed findings.

    result = execute(run, task)       # on a worker thread, inside progress.task(...)

* **Sales analyst** (a model decision, code numbers). Round 1's minimum (``planner.
  round1_minimum``) is a sales task of its own with preset cuts: the standard splits, run by
  code with no model call. In the other tasks the model picks up to 3 cuts from the typed list
  this scope allows (``dims.allowed``: an enum in the tool schema), told which ones code
  already measures (a repeat is skipped); code checks the picks and runs each cut
  (``cuts.run_cut``: SQL compiled by code for each period, never written by a model). Then the
  model may pick up to 2 drill-downs (a cut inside one top member of ANY round-1 cut, the
  standard splits included: the task waits briefly for the minimum's task); code checks and
  runs them. One repair per pick with the problems quoted; then nothing is added (the
  standard splits stand) and no drill-down. Lines are written by code.
* **Forecast check** (tool only, no model). See ``forecast``.
* **Documents** (the governed documents route). Code finds the eligible promotions and data
  notes (dates and channel checked against the warehouse rows), ``DocIndex.retrieve`` ranks
  them for a code-built query, ``rag.answer_from_documents`` has the model cite the ones that
  answer it (its own number check applies). Cited passages only. Nothing found is a finding
  with status ``nothing``, not a failure.
* **Relationships** (the graph route). A code-built question ("which product models are in
  the Touring Bikes subcategory?") through ``graph_chat.graph_answer``: text-to-Cypher under its
  guard, the answer a template over the rows. Skipped when no knowledge graph is set up.

Stages reported (``progress.stage``): ``pick_cuts``, ``run_cut``, ``pick_drills`` (sales);
``call_tool`` (forecast); ``retrieve``, then ``write_answer`` / ``check`` inside the documents
route; ``write_cypher`` / ``run_cypher`` / ``write_answer`` inside the graph route. A cut's
queries (and the forecast check's actuals) are compiled by code, so they run under
``progress.reporting(None)``: one ``run_cut`` (or ``call_tool``) stage, no inner ``write_sql`` /
``run_sql`` stages that would read as a model writing SQL.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from datetime import date
from typing import Any

from agentic_reporting.agents.investigation import code_first
from agentic_reporting.agents.investigation import cuts as cutmod
from agentic_reporting.agents.investigation.dims import allowed, by_name
from agentic_reporting.agents.investigation.lines import Lines, nice, plain_label, stops, table_value
from agentic_reporting.agents.investigation.plan import Cut, Within
from agentic_reporting.agents.investigation.planner import RELATIONS, ModelAsk, ask_model, scope_lines
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import (
    Found,
    Result,
    Task,
    cut_picks_model,
    drill_picks_model,
)
from agentic_reporting.agents.investigation.wire import ReviewTarget, WireFinding, WireSource, WireTable
from agentic_reporting.core import progress
from agentic_reporting.data.doc_index import SearchScope
from agentic_reporting.data.schema_graph import DEFAULT_METRICS

PICK_TOKENS = 400
MINIMUM_WAIT_S = 5.0         # how long the analyst's drill-down waits for round 1's minimum
SHOWN = 5                    # members written as lines per cut (the table shows all)
DOC_SOURCES = ("promotion", "data_note")
DOC_K = 6
CHANNEL_OF_TABLE = {"FactResellerSales": "Reseller", "FactInternetSales": "Internet"}
PROMO_CHANNEL = {"Reseller": "Reseller", "Customer": "Internet"}
_ISO_RE = re.compile(r"\b(20\d\d)-(\d\d)(?:-\d\d)?\b")
_MONTHS = {m.lower(): i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August", "September",
     "October", "November", "December"], 1)}
_SHORT = {k[:3]: v for k, v in _MONTHS.items()}
_MONTH_YEAR_RE = re.compile(r"\b(?:\d{1,2}\s+)?(" + "|".join(
    sorted([*_MONTHS, *_SHORT], key=len, reverse=True)) + r")\.?\s+(20\d\d)\b", re.I)


def execute(run: Run, task: Task) -> Result:
    t0 = time.perf_counter()
    fn = {"sales": sales, "forecast": forecast, "documents": documents,
          "relationships": relationships}[task.agent]
    res: Result = fn(run, task)
    res.ms = int((time.perf_counter() - t0) * 1000)
    return res


# --- sales analyst -------------------------------------------------------------------------------

def _within_scope(run: Run, within: Within | None) -> Any:
    if within is None:
        return run.scope
    f = cutmod._within_filter(within, run.scope, run.db, DEFAULT_METRICS)
    return run.scope.model_copy(update={"filters": [*run.scope.filters, f]})


def cut_title(run: Run, cut: Cut) -> str:
    t = plain_label(run.scope.metric_label)
    t += f" by {cut.dimension_label or cut.dimension}" if cut.dimension else ""
    if cut.within is not None:
        t += f", inside {cut.within.member}"
    return t


def cut_finding(run: Run, task: Task, cut: Cut) -> Found:
    """A cut as a finding: lines and table written by code from the cut's numbers."""
    ln = Lines(run.scope)
    status = {"ok": "ok", "inconsistent": "unchecked", "refused": "failed",
              "empty": "nothing"}[cut.status]
    lines: list[str] = []
    if cut.status == "ok":
        if cut.within is not None:
            lines.append(f"Inside {cut.within.member}: {ln.value('a', cut.total_a)} to "
                         f"{ln.value('b', cut.total_b)}, change "
                         f"{ln.value('c', cut.change, signed=True)}"
                         + (f" ({ln.pct('p', cut.change_pct)})" if cut.change_pct is not None
                            else ""))
        inside = cut.within.member if cut.within is not None else None
        lines += [ln.member(f"m{i}", m, cut.change, run.total.change, inside)
                  for i, m in enumerate(cut.members[:SHOWN])]
        rest = cut.members[SHOWN:] + ([cut.others] if cut.others else [])
        if rest and not run.scope.additive:
            # a percent (ratio) is never added across parts: no figure (the note says how many
            # parts the table shows; a line holds only numbers the rows support)
            lines.append("More parts are in the table, not added up: a percent cannot be "
                         "summed across parts.")
        elif rest:
            ch = sum(m.change or 0 for m in rest)
            lines.append(ln.member("o", rest[0], cut.change, inside=inside) if len(rest) == 1 else
                         f"{len(rest)} more parts together: change "
                         f"{ln.value('r', ch, signed=True)}")
    table = None
    if cut.members:
        rows = [[m.label, table_value(m.a), table_value(m.b), table_value(m.change),
                 round(100 * m.share, 1) if m.share is not None else None]
                for m in [*cut.members, *([cut.others] if cut.others else [])]]
        table = WireTable(columns=[cut.dimension_label or "part", nice(run.periods.a),
                                   nice(run.periods.b), "change", "share of change (%)"],
                          rows=rows)
    w = WireFinding(task_id=task.id, agent="sales", title=cut_title(run, cut), status=status,
                    lines=lines, table=table, queries=[q for q in (cut.sql_a, cut.sql_b) if q],
                    note=cut.note)
    return Found(wire=w, cut=cut, retryable=True)


def pick_cuts(run: Run, task: Task, options: list[str]) -> tuple[list[str], str]:
    """The model picks cuts from ``options`` (told which ones round 1's minimum measures);
    checked; one repair; else nothing is added when the minimum ran (the standard splits
    stand), or the standard cuts when it did not (a drill-down task, or no minimum)."""
    most = run.caps.cuts_per_task
    schema = cut_picks_model(options, most)
    system = run.pb.prompt("cuts", max_cuts=most)
    user = "\n".join([
        f"QUESTION: {run.question}", f"ASK: {task.ask}", "SCOPE (resolved by code):",
        *[f"- {x}" for x in scope_lines(run)],
        *([f"INSIDE: {by_name(task.within.dimension).label} = {task.within.member}"]
          if task.within else []),
        "CUTS (name: what it splits by):", *[f"- {c}: {by_name(c).label}" for c in options],
        *(["ALREADY MEASURED (by code; do not pick): "
           + ", ".join(c for c in run.minimum_cuts if c in options)]
          if task.within is None and run.minimum_cuts else []),
        *(["PROBLEMS:", *[f"- {p}" for p in task.problems]] if task.problems else []),
        "", "Return the picks as JSON only."])

    def validate(p: Any) -> tuple[list[str], list[str]]:
        picks = list(dict.fromkeys(p.cuts))
        bad = [c for c in picks if c not in options]
        return picks, ([f"not in CUTS: {bad}"] if bad else []) + (
            [] if picks else ["pick at least one cut"])

    with progress.stage("pick_cuts"):
        picks, source, _, rec = ask_model(run, ModelAsk("cuts", system, user, schema, PICK_TOKENS),
                                          validate)
    task_rec = run.record.setdefault("tasks", {}).setdefault(task.id, {})
    task_rec.setdefault("picks", []).append({"kind": "cuts", "source": source, **rec})
    if picks is None:
        if run.minimum_cuts and task.within is None:   # the standard splits ran already
            return [], "standard"
        std = [c for c in run.pb.agents.standard_cuts if c in options][:most]
        return std or options[:most], "standard"
    return picks[:most], source


def _inside_options(run: Run, found: list[Found]) -> dict[str, tuple[str, str, list[str]]]:
    """"channel: Reseller" -> (cut, member, cuts allowed inside it), for the top two members of
    each checked-ok cut that moved with the total (never "(none)" or the folded others)."""
    out: dict[str, tuple[str, str, list[str]]] = {}
    for f in found:
        c = f.cut
        if c is None or c.status != "ok" or c.dimension is None or c.within is not None:
            continue
        for m in sorted((m for m in c.members if (m.share or 0) > 0
                         and m.label != cutmod.NO_LABEL), key=lambda m: -(m.share or 0))[:2]:
            w = Within(dimension=c.dimension, member=m.label)
            try:
                inside = allowed(_within_scope(run, w), run.db)
            except Exception:  # noqa: BLE001  a member that cannot be a filter offers no drill
                continue
            if inside:
                out[f"{c.dimension_label}: {m.label}"] = (c.dimension, m.label, inside)
    return out


def pick_drills(run: Run, task: Task, found: list[Found]) -> tuple[list[tuple[Within, str]], str]:
    opts = _inside_options(run, found)
    most = run.caps.drills_per_task
    if not opts or most == 0:
        return [], "none"
    every = sorted({c for _, _, cs in opts.values() for c in cs})
    schema = drill_picks_model(list(opts), every, most)
    system = run.pb.prompt("drills", max_drills=most)
    results = [line for f in found if f.cut is not None and f.cut.status == "ok"
               for line in [f.wire.title, *[f"  {x}" for x in f.wire.lines]]]
    user = "\n".join([
        f"QUESTION: {run.question}", f"ASK: {task.ask}", "RESULTS (written by code):", *results,
        "INSIDE (a part you may split again):", *[f"- {k}" for k in opts],
        "CUTS (name: what it splits by):", *[f"- {c}: {by_name(c).label}" for c in every],
        "", "Return the drill-downs as JSON only (an empty list is fine)."])

    def validate(p: Any) -> tuple[list[tuple[Within, str]], list[str]]:
        out, problems = [], []
        for d in p.drills:
            cut, member, inside = opts[d.inside]
            if d.cut not in inside:
                problems.append(f"{d.cut} cannot split {d.inside} (allowed: {inside})")
            elif (Within(dimension=cut, member=member), d.cut) not in out:
                out.append((Within(dimension=cut, member=member), d.cut))
        return out[:most], problems

    with progress.stage("pick_drills"):
        drills, source, _, rec = ask_model(run, ModelAsk("drills", system, user, schema, PICK_TOKENS),
                                           validate)
    run.record.setdefault("tasks", {}).setdefault(task.id, {}).setdefault("picks", []).append(
        {"kind": "drills", "source": source, **rec})
    return (drills or []), (source if drills is not None else "none (model failed)")


def cut_key(name: str, within: Within | None) -> tuple[str, str, str | None, str | None]:
    """A cut's identity in one run: the dimension and inside which member (the scope's filters
    are the run's own, the same for every task)."""
    return ("cut", name, within.dimension if within else None, within.member if within else None)


def sales(run: Run, task: Task) -> Result:
    if task.id != run.minimum_task:
        return _sales(run, task)
    try:                                       # round 1's minimum: its findings, then the event
        res = code_first.keep_what_stands_out(run, _sales(run, task))
        run.minimum_found = list(res.found)
        return res
    finally:
        run.minimum_done.set()


def _round1_found(run: Run, task: Task, found: list[Found]) -> list[Found]:
    """The round-1 cuts a drill-down may choose from: this task's own and the minimum's (the
    standard splits), waiting at most ``MINIMUM_WAIT_S`` for the minimum's task to end."""
    if not run.minimum_task or task.id == run.minimum_task or task.round != 1:
        return found
    run.minimum_done.wait(MINIMUM_WAIT_S)
    return [*run.minimum_found, *found]


def _sales(run: Run, task: Task) -> Result:
    try:
        scope = _within_scope(run, task.within)
    except Exception as e:  # noqa: BLE001
        return Result(task.id, "failed", note=f"cannot split inside {task.within}: {e}")
    options = _offered_cuts(run, task, scope)
    if not options:
        return Result(task.id, "failed", note="no cut can split this scope")
    picks, source = _choose_cuts(run, task, options)
    if task.cuts and not picks:
        return Result(task.id, "failed", note=f"the preset cuts {task.cuts} cannot split this scope")
    if source == "standard":
        run.board.step(task, "standard cuts (the model's picks failed)" if picks else
                       "no added splits (the model's picks failed; the standard splits stand)")
    found: list[Found] = []
    repeats = _run_cuts(run, task, [*_named_cuts(run, task, options), *picks], found)
    if task.within is None and not task.cuts and run.caps.drills_per_task:
        repeats += _run_drills(run, task, found)
    return _sales_result(run, task, found, repeats)


def _offered_cuts(run: Run, task: Task, scope: Any) -> list[str]:
    """The cuts that can split the task's scope; on a retry, without the ones that failed."""
    options = allowed(scope, run.db)
    if task.problems:                         # a retry: the failed cuts are not offered again
        failed = {f.cut.dimension for f in run.board.found.get(task.id, []) if f.cut
                  and f.wire.status in ("failed", "unchecked")}
        options = [c for c in options if c not in failed] or options
    return options


def _named_cuts(run: Run, task: Task, options: list[str]) -> list[str]:
    """The splits the question names: round 1's minimum runs them (preset), else the analyst."""
    named = run.named_cuts if task.round == 1 and not run.minimum_task else []
    return [c for c in [*named, *task.require] if c in options]


def _choose_cuts(run: Run, task: Task, options: list[str]) -> tuple[list[str], str]:
    """``(cuts, source)``: a playbook rule's preset cuts (no model pick), else the analyst's."""
    if task.cuts:
        return [c for c in task.cuts if c in options], "preset"
    return pick_cuts(run, task, options)


def _measure(run: Run, task: Task, name: str, within: Within | None) -> Found | None:
    """Claim the cut for this task and run it (SQL by code); None when another task of the run
    already measured it."""
    if not run.claim(cut_key(name, within), task.id):
        return None
    run.board.step(task, f"by {by_name(name).label}"
                   + (f", inside {within.member}" if within else ""))
    with progress.stage("run_cut"), progress.reporting(None):    # SQL compiled by code
        cut = cutmod.run_cut(run.scope, name, run.periods, run.db,
                             cutmod.CutOptions(within=within))
    return cut_finding(run, task, cut)


def _run_cuts(run: Run, task: Task, names: list[str], found: list[Found]) -> int:
    """Run ``names`` in order into ``found``, up to the cap and while the task is open (a name
    already measured: the next one). Returns how many were already measured."""
    repeats = 0
    cap = max(run.caps.cuts_per_task, len(task.cuts))     # a preset list runs whole
    for name in dict.fromkeys(names):
        if len(found) >= cap or task.id in run.board.closed:
            break
        f = _measure(run, task, name, task.within)
        if f is None:
            repeats += 1
            continue
        found.append(f)
    return repeats


def _run_drills(run: Run, task: Task, found: list[Found]) -> int:
    """The drill-downs the analyst picks from round 1's cuts, run into ``found`` while the task
    is open. Returns how many were already measured."""
    repeats = 0
    drills, _ = pick_drills(run, task, _round1_found(run, task, found))
    for w, name in drills:
        if task.id in run.board.closed:   # its time is up: claim nothing more
            break
        f = _measure(run, task, name, w)
        if f is None:
            repeats += 1
            continue
        found.append(f)
    return repeats


def _sales_result(run: Run, task: Task, found: list[Found], repeats: int) -> Result:
    """The task's result: done with its cuts, or skipped when it added nothing new."""
    if not found and repeats:
        return Result(task.id, "skipped", note="Already measured in round 1."
                      if task.round > 1 else "Already measured by another task.",
                      record={"repeats": repeats})
    if not found and run.minimum_task and task.round == 1 and task.id != run.minimum_task:
        return Result(task.id, "skipped", note="Added nothing to the standard splits.")
    return Result(task.id, "done", found=found, record={"repeats": repeats, "cuts": [
        {"dimension": f.cut.dimension, "within": f.cut.within.model_dump() if f.cut.within
         else None, "status": f.cut.status, "members": len(f.cut.members),
         "sql": [f.cut.sql_a, f.cut.sql_b]} for f in found if f.cut]})


# --- forecast check ---------------------------------------------------------------------------------

def forecast(run: Run, task: Task) -> Result:
    """Tool-only specialist: no model. Code builds the tool call (``forecast_evidence``: the
    series from the scope, the months of period B), validates it against the tool's contract,
    reads it through the forecast MCP client, and says inside or outside the band, or "not
    comparable" with the reason."""
    from agentic_reporting.agents.investigation.forecast_evidence import EvidenceOptions, expected
    with progress.stage("call_tool"), progress.reporting(None):   # the actuals: SQL by code
        ev = expected(run.scope, run.periods, run.db, run.forecasts,
                      EvidenceOptions(run.completeness, gaps=run.gaps))
    run.board.step(task, f"{ev.tool or 'no tool call'}"
                   + (f" for the {ev.series} series" if ev.series else ""))
    ln = Lines(run.scope.model_copy(update={"unit": "units", "aggregation": "sum"}))
    lines: list[str] = []
    what = f"{'total' if ev.series == 'total' else ev.series} units"
    level = f"{ev.level}% band" if ev.level else "band"     # the config's level, not typed here
    for r in ev.rows:
        if ev.status in ("inside", "outside") and r.actual is not None:
            band = (f" (band {ln.value('p10', r.p10)} to {ln.value('p90', r.p90)})"
                    if r.p10 is not None and r.p90 is not None else "")
            verdict = (r.inside if r.inside is not None else ev.status == "inside")
            lines.append(f"Forecast for {what} in {r.period} (p50): {ln.value('p50', r.p50)}"
                         f"{band}; actual {ln.value('actual', r.actual)}: "
                         f"{'inside' if verdict else 'outside'} the {level}.")
    if ev.status == "not_comparable":
        who = stops(run.gaps, run.periods) or "a source's data stops inside the period"
        lines.append(f"The forecast for {what} cannot be compared with the actual: "
                     + (f"{who}." if run.completeness.incomplete
                        else "the period is not whole months."))
    if ev.status == "no_record":
        lines.append("No forecast record for this scope.")
    status = "nothing" if ev.status == "no_record" else "ok"
    title = "Forecast against actual" + (f" ({ev.series})" if ev.series else "")
    call = f"{ev.tool} {json.dumps(ev.arguments, sort_keys=True)}" if ev.tool else ""
    w = WireFinding(task_id=task.id, agent="forecast", title=title, status=status, lines=lines,
                    table=WireTable(columns=["period", "p10", "p50", "p90", "actual"],
                                    rows=[[r.period, r.p10, r.p50, r.p90, r.actual]
                                          for r in ev.rows]) if ev.rows else None,
                    queries=[call] if call else [], note=ev.note)
    from agentic_reporting.core.demand_review import review_target  # ADR-0036: None while it is off
    if (target := review_target(ev)) is not None:
        w.review_target = ReviewTarget(**target)
    return Result(task.id, "done", found=[Found(wire=w, evidence=ev)],
                  record={"tool": ev.tool, "arguments": ev.arguments, "status": ev.status,
                          "rows": len(ev.rows)})


# --- documents -------------------------------------------------------------------------------------

def scope_channel(run: Run) -> str | None:
    """"Reseller" / "Internet" when the scope is one channel, else None."""
    from agentic_reporting.agents.sales_chat.chat import knowledge
    g, _ = knowledge(run.db)
    table = g.nodes[f"metric:{run.scope.metric}"]["table"]
    if table in CHANNEL_OF_TABLE:
        return CHANNEL_OF_TABLE[table]
    for f in run.scope.filters:
        if f.column.endswith(".Channel") and len(f.values) == 1:
            return f.values[0]
    return None


def promotion_rows(db: Any, names: list[str]) -> dict[str, dict[str, Any]]:
    """The warehouse rows of the named promotions (dates, type, category, discount)."""
    if not names:
        return {}
    conn = sqlite3.connect(f"file:{run_path(db)}?mode=ro", uri=True)
    try:
        q = ("SELECT EnglishPromotionName, EnglishPromotionType, EnglishPromotionCategory, "
             "DiscountPct, substr(StartDate, 1, 10), substr(EndDate, 1, 10) FROM DimPromotion "
             f"WHERE EnglishPromotionName IN ({','.join('?' * len(names))})")
        rows = conn.execute(q, names).fetchall()
    finally:
        conn.close()
    return {r[0]: {"name": r[0], "type": r[1], "category": r[2], "discount_pct": r[3],
                   "start": r[4], "end": r[5]} for r in rows}


def run_path(db: Any) -> str:
    from pathlib import Path
    return Path(db).resolve().as_posix()


def promotion_counts(row: dict[str, Any], run: Run, channel: str | None) -> tuple[bool, str]:
    """A promotion counts when it overlaps period A or B AND began or ended within the two
    periods (a programme that ran through both says nothing about the change), is a real
    promotion (not "No Discount"), and is for the scope's channel. Code, from the row."""
    a, b = run.periods.a, run.periods.b
    s, e = row["start"], row["end"]
    if row["type"] == "No Discount":
        return False, "not a promotion"
    if PROMO_CHANNEL.get(row["category"]) not in (None, channel) and channel is not None:
        return False, f"for {row['category']} customers, not {channel}"
    overlaps = (s <= a.end and e >= a.start) or (s <= b.end and e >= b.start)
    if not overlaps:
        return False, "ran outside both periods"
    if not (a.start <= s <= b.end or a.start <= e <= b.end):
        return False, "ran through both periods unchanged"
    return True, ""


def note_months(text: str) -> set[str]:
    """The year-months a data note mentions ("29 Nov 2013", "2013-11-29", "December 2013")."""
    out = {f"{y}-{m}" for y, m in _ISO_RE.findall(text)}
    for m in _MONTH_YEAR_RE.finditer(text):
        key = m.group(1).lower()
        month = _MONTHS.get(key) or _SHORT.get(key[:3])
        out.add(f"{m.group(2)}-{month:02d}")
    return out


def note_counts(chunk: Any, run: Run, channel: str | None) -> bool:
    lo, hi = run.periods.a.start[:7], run.periods.b.end[:7]
    if not any(lo <= ym <= hi for ym in note_months(chunk.text + " " + chunk.title)):
        return False
    title = chunk.title.lower()
    named = {c for c in ("Reseller", "Internet") if c.lower() in title}
    return channel is None or not named or channel in named


def eligible(run: Run, task: Task) -> tuple[list[Any], dict[str, dict[str, Any]]]:
    """The promotions and data notes that may be evidence for this scope and these periods,
    found by code; with ``task.terms``, only those whose title names a term's first word."""
    docs = run.docs
    chunks = [c for c in docs.chunks if c.source in DOC_SOURCES]
    channel = scope_channel(run)
    promos = promotion_rows(run.db, [c.entities.get("DimPromotion.EnglishPromotionName", "")
                                     for c in chunks if c.source == "promotion"])
    out = []
    for c in chunks:
        if c.source == "promotion":
            row = promos.get(c.entities.get("DimPromotion.EnglishPromotionName", ""))
            if row is None or not promotion_counts(row, run, channel)[0]:
                continue
        elif not note_counts(c, run, channel):
            continue
        out.append(c)
    if task.terms:
        words = [t.split()[0].lower() for t in task.terms if t.split()]
        out = [c for c in out if any(re.search(rf"\b{re.escape(w)}", c.title.lower())
                                     for w in words)]

    def order(c: Any) -> tuple[int, int, str]:
        """Data notes first, then promotions, the shortest (most specific) first."""
        row = promos.get(c.entities.get("DimPromotion.EnglishPromotionName", ""))
        if row is None:
            return 0, 0, c.id
        days = (date.fromisoformat(row["end"]) - date.fromisoformat(row["start"])).days
        return 1, days, c.id
    return sorted(out, key=order), promos


def doc_question(run: Run, task: Task) -> str:
    what = plain_label(run.scope.metric_label).lower()
    flt = "; ".join(f"{f.label} {', '.join(f.values)}" for f in run.scope.filters)
    about = f"{what}{' (' + flt + ')' if flt else ''}"
    if task.terms:
        about += f", and {', '.join(task.terms)}"
    return (f"Which promotions or notes about the data concern {about} between "
            f"{run.periods.a.start} and {run.periods.b.end}?")


def doc_line(c: Any, promos: dict[str, dict[str, Any]], ln: Lines) -> str:
    if c.source == "promotion":
        r = promos[c.entities["DimPromotion.EnglishPromotionName"]]
        ln.name(r["name"])
        return (f"Promotion {r['name']}: {r['type']}, for {r['category']}, "
                f"{ln.pct('disc', 100 * float(r['discount_pct']), signed=False)} discount, "
                f"ran {r['start']} to {r['end']} [{c.id}].")
    return f"Data note: {c.title.split(', ', 1)[-1]} [{c.id}]."


def documents(run: Run, task: Task) -> Result:
    from agentic_reporting.agents.sales_chat.rag import answer_from_documents
    cands, promos = eligible(run, task)
    run.board.step(task, f"{len(cands)} promotions or data notes in the two periods"
                   + (f", naming {', '.join(task.terms)}" if task.terms else ""))
    title = "Promotions and data notes" + (f" for {', '.join(task.terms)}" if task.terms else "")
    rec: dict[str, Any] = {"eligible": [c.id for c in cands]}
    if not cands:
        w = WireFinding(task_id=task.id, agent="documents", title=title, status="nothing",
                        lines=["No promotion or data note was recorded for this scope in the "
                               "two periods."])
        return Result(task.id, "done", found=[Found(wire=w)], record=rec)
    q = doc_question(run, task)
    passages = cands
    if run.docs.index is not None:
        with progress.stage("retrieve"):
            r = run.docs.index.retrieve(q, k=DOC_K, scope=SearchScope(only={c.id for c in cands}))
        run.meter.add_cost(task.id, r.embed_cost_usd)
        passages = [h.chunk for h in r.hits] or cands[:DOC_K]
    else:
        passages = cands[:DOC_K]
    note = ""
    try:
        # only the citations are kept: the lines below are written by code (ADR-0035)
        res = answer_from_documents(q, passages, run.docs.provider, citations_only=True)
        cited = [c["id"] for c in res.citations] if res.found else []
        rec.update(answer_mode=res.answer_mode, model=res.model, problems=res.problems,
                   cited=cited)
        if not res.found and res.problems:          # the model failed, not "nothing found"
            raise RuntimeError("; ".join(res.problems)[:200])
    except Exception as e:  # noqa: BLE001  the documents are listed by code instead
        cited = [c.id for c in passages]
        note = (f"listed by code: the documents model did not answer "
                f"({type(e).__name__}: {str(e)[:120]})")
        rec["error"] = note
    by_id = {c.id: c for c in passages}
    keep = [by_id[i] for i in cited if i in by_id]
    if task.terms:      # a search on the movers' names: a promotion that names one is kept
        have = {c.id for c in keep}
        named = [c for c in cands if c.source == "promotion" and c.id not in have]
        if named:
            keep += named
            rec["named_by_code"] = [c.id for c in named]
    if not keep:
        w = WireFinding(task_id=task.id, agent="documents", title=title, status="nothing",
                        lines=["The promotions and data notes of the two periods say nothing "
                               "about this scope."],
                        queries=[q], note=note)
        return Result(task.id, "done", found=[Found(wire=w)], record=rec)
    ln = Lines(run.scope)
    lines = [doc_line(c, promos, ln) for c in keep]
    rest = len({c.id for c in cands} - {c.id for c in keep})     # eligible, not cited: by code
    if rest:            # in the note, not a line: a line holds only numbers the rows support
        note = (f"{note} {rest} more promotion{'s' if rest != 1 else ''} or data "
                f"note{'s' if rest != 1 else ''} in these periods "
                f"{'was' if rest == 1 else 'were'} not cited.").strip()
    rec["not_cited"] = rest
    w = WireFinding(task_id=task.id, agent="documents", title=title, status="ok",
                    lines=lines,
                    sources=[WireSource(id=c.id, title=c.title) for c in keep],
                    queries=[q], note=note)
    rows = [promos[c.entities["DimPromotion.EnglishPromotionName"]] for c in keep
            if c.source == "promotion"]
    return Result(task.id, "done", found=[Found(wire=w, rows=rows)], record=rec)


# --- relationships --------------------------------------------------------------------------------

def relationships(run: Run, task: Task) -> Result:
    from agentic_reporting.agents.sales_chat.chat import knowledge
    from agentic_reporting.agents.sales_chat.graph_chat import graph_answer
    if run.graph is None:
        return Result(task.id, "failed", note="no knowledge graph is set up here")
    if not task.mover or task.mover_cut not in RELATIONS:
        return Result(task.id, "failed", note="no name to look up in the knowledge graph")
    q = RELATIONS[task.mover_cut].format(m=task.mover)
    if not run.claim(("relationships", q), task.id):
        return Result(task.id, "skipped", note="Already answered in this investigation.")
    run.board.step(task, q)
    _, idx = knowledge(run.db)
    ans = graph_answer(q, idx, run.graph, run.db)
    rec = {"question": q, "status": ans.status, "cypher": ans.cypher, "rows": len(ans.rows)}
    if ans.status != "answered":
        w = WireFinding(task_id=task.id, agent="relationships", title=f"What belongs to "
                        f"{task.mover}", status="failed", note=ans.text[:300])
        return Result(task.id, "done", found=[Found(wire=w)], record=rec)
    names = sorted({str(r[-1]) for r in ans.rows if r and r[-1] is not None})
    kind = q.split(" are in ")[0].replace("Which ", "")
    # names only, no numbers (no count either: the writer's number check would see an
    # unbound number); the table lists every name
    lines = [f"{task.mover} holds these {kind}: {', '.join(names[:12])}"
             + (", and more (the table lists every one)" if len(names) > 12 else "") + "."]
    w = WireFinding(task_id=task.id, agent="relationships", title=f"What belongs to {task.mover}",
                    status="ok" if names else "nothing", lines=lines,
                    table=WireTable(columns=list(ans.columns), rows=[list(r) for r in ans.rows]),
                    queries=[ans.cypher] if ans.cypher else [])
    return Result(task.id, "done", found=[Found(wire=w, rows=[{"name": n} for n in names])],
                  record=rec)
