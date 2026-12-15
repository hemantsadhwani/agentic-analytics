"""The answer: lines written by code, and a short summary a model writes from them, checked.

1. **Code writes the lines** from checked findings only: the data gap first when a period is
   missing a source for a material share of its days (with the like-for-like figure), the
   headline (from, to, change, percent), a short note when the gap is minor (November 2013:
   reseller data stops one day before the month ends; the full comparison stays the
   headline), the top movers of each cut with their share of the change ("moved the other
   way" for a part that went against the total), what the forecast expected, what was
   recorded at the same time (with its source), and what could not be checked or did not
   finish. Every number in a line is a fact (``lines.Lines``).
2. **A model writes a summary** of at most 3 sentences from those lines only. It is checked:
   every number against the lines' facts (``check.check_section``), the cause words, the
   length, and the attribution: a part's figure next to that part's name, "moved the other
   way" only of a part that did (``checker.attribution_problems``). One repair with the
   problems quoted. Then the answer is the code lines alone
   (``answer_mode="code"``).
3. **The completeness verdict, the headline and a comparable forecast verdict are always
   code's**: the text is the data-gap lines (if any), then the code's headline (metric, both
   values, change, percent), then the model's summary, whatever the model wrote, then the
   forecast line when the actual can be compared with the band (inside or outside). The model
   is told code adds it; code drops any model sentence about the forecast or its band
   (``checker.drop_forecast_sentences``), so the verdict is said exactly once.
4. **The code-written answer** (no summary passed, or every model sentence only repeated the
   headline or spoke of the forecast) carries one line per kind of evidence, in this order
   (``fallback``): the first "By" line (the planner's first cut, the biggest movers), the
   forecast verdict when it is comparable, and what the documents agent cited ("At the same
   time, 2 promotions ran (...)"). Each is code's own line, so the model's sentence cap does
   not apply to them.
"""

from __future__ import annotations

import calendar
import json
import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field

from agentic_reporting import progress
from agentic_reporting.investigate.checker import (
    check_text,
    drop_forecast_sentences,
    drop_headline_repeats,
    summary_of,
)
from agentic_reporting.investigate.limits import CapReached, bounded
from agentic_reporting.investigate.lines import (
    Lines,
    direction,
    gap_line,
    nice,
    plain_label,
    plain_period,
    possessive,
    stops,
)
from agentic_reporting.investigate.plan import Period
from agentic_reporting.investigate.run import Run
from agentic_reporting.investigate.tasks import Found

SUMMARY_TOKENS = 500
MOVERS_PER_CUT = 3
DOCS_SHOWN = 4


class Summary(BaseModel):
    text: str = Field(description="the summary: at most three plain sentences")


@dataclass
class Written:
    text: str
    answer_mode: str                      # "model" | "code"
    lines: list[str]
    lead: list[str]
    facts: dict[str, float]
    check: dict[str, Any]
    record: dict[str, Any] = field(default_factory=dict)


def _gap_lines(run: Run, ln: Lines) -> tuple[list[str], list[str]]:
    """(lead lines for material gaps, note lines for minor gaps)."""
    lead, minor = [], []
    pp = run.periods
    material = run.pb.rules.data_gap.material_share
    for i, g in enumerate(run.gaps):
        # the same plain words as the data notes (lines.gap_line); numbers through ``ln``
        text = gap_line(g, pp, material, lambda k, v, i=i: ln.value(f"gap{i}.{k}", v))
        if g.share >= material:
            lead.append(f"Data gap: {text} The periods are not like for like.")
        else:
            minor.append(f"Note: {text}")
    if lead:
        c = run.like
        if c is not None and c.status == "ok" and run.completeness.complete_filter is not None:
            f = run.completeness.complete_filter
            lead.append(f"Like for like ({', '.join(f.values)} only, the sources complete in "
                        f"both periods): {ln.value('like.a', c.total_a)} in {plain_period(pp.a)} "
                        f"to {ln.value('like.b', c.total_b)} in {plain_period(pp.b)}, change "
                        f"{ln.value('like.change', c.change, signed=True)}"
                        + (f" ({ln.pct('like.pct', c.change_pct)})." if c.change_pct is not None
                           else "."))
        else:
            lead.append("There is no like-for-like comparison: no source is complete in both "
                        "periods.")
    return lead, minor


def headline(run: Run, ln: Lines) -> str:
    """The answer's first sentence, always written by code: the metric, both period values,
    the change and the percent ("Reseller sales rose from 7,534,276 in Q4 2012 to 10,542,661
    in Q1 2013 (+3,008,385, +39.9%)."); a percent metric's change in points."""
    t, pp = run.total, run.periods
    verb = ("rose" if (t.change or 0) > 0 else "fell" if (t.change or 0) < 0
            else "did not change")
    change = ln.value('total.change', t.change, signed=True)
    pct = f", {ln.pct('total.pct', t.change_pct)}" if t.change_pct is not None else ""
    return (f"{plain_label(run.scope.metric_label)} {verb} from {ln.value('total.a', t.total_a)} "
            f"in {plain_period(pp.a)} to {ln.value('total.b', t.total_b)} in "
            f"{plain_period(pp.b)} ({change}{pct}).")


def mover_line(run: Run, f: Found, ln: Lines, n: int) -> str | None:
    c = f.cut
    if c is None or not c.members:
        return None
    key = f"cut{n}"
    parts = []
    for i, m in enumerate(c.members[:MOVERS_PER_CUT]):
        if m.change is None:
            continue
        ln.name(m.label)
        who = m.label
        p = f"{m.label} {ln.value(f'{key}.{i}.change', m.change, signed=True, owner=who)}"
        other = False
        if not run.scope.additive:          # a percent: no share, nothing summed, no "of the"
            pass
        elif c.within is not None:          # a drill-down: its share of THAT mover's change
            mover = c.within.member
            if m.share is not None and m.share > 0:
                pct = ln.pct(f'{key}.{i}.share', 100 * m.share, signed=False, owner=who,
                             base=mover)
                p += f" ({pct} of {possessive(mover)} {direction(c.change)})"
            elif m.share is not None:
                p += f" (moved the other way inside {mover})"
                other = True
        elif m.share is not None and m.change:
            other = m.share <= 0
            p += (f" ({ln.pct(f'{key}.{i}.share', 100 * m.share, signed=False, owner=who, base='whole')} "
                  f"of the {direction(c.change)})" if m.share > 0 else " (moved the other way)")
        ln.part(m.label, other)
        parts.append(p)
    if not parts:
        return None
    where = f"By {c.dimension_label}"
    if c.within is not None:
        ln.name(c.within.member)
        ln.insides.add(c.within.member)
        where += (f" inside {c.within.member} ({possessive(c.within.member)} change "
                  f"{ln.value(f'{key}.within', c.change, signed=True, owner=c.within.member)})")
    return f"{where}: " + "; ".join(parts) + "."


def promotion_line(run: Run, f: Found, ln: Lines, n: int) -> str | None:
    """The coincidence tested: the mover's change split by promotion type, each share of the
    mover's own change bound to its promotion type ("Inside Touring Bikes by promotion type:
    No Discount 62.4% of Touring Bikes' rise, New Product 26.3%, Volume Discount 11.3%.")."""
    c = f.cut
    if c is None or c.within is None or not c.members or not c.change:
        return None
    parts = []
    for i, m in enumerate(c.members[:MOVERS_PER_CUT]):
        if m.change is None or m.share is None:
            continue
        ln.name(m.label)
        if m.share > 0:
            pct = ln.pct(f"promo{n}.{i}.share", 100 * m.share, signed=False, owner=m.label,
                         base=c.within.member)
            parts.append(f"{m.label} {pct}" + (f" of {possessive(c.within.member)} "
                                               f"{direction(c.change)}" if not parts else ""))
            ln.part(m.label, False)
        else:
            parts.append(f"{m.label} moved the other way")
            ln.part(m.label, True)
    if not parts:
        return None
    ln.name(c.within.member)
    ln.insides.add(c.within.member)
    return f"Inside {c.within.member} by promotion type: " + ", ".join(parts) + "."


def _month(ym: str) -> str:
    """"2013-06" -> "June 2013"."""
    return nice(Period(label=ym, start=f"{ym}-01", grain="month",
                       end=f"{ym}-{calendar.monthrange(int(ym[:4]), int(ym[5:7]))[1]:02d}"))


def forecast_line(f: Found, ln: Lines, where: str = "") -> str | None:
    """The forecast verdict in one plain sentence; the band's level ("80%") and every number
    are facts ("Forecast check: the actual 9,662 total units in June 2013 was outside the 80%
    band the forecast expected (p50 11,505)."; the band's ends too when the tool returned them).
    ``where``: which source stops, and where (``lines.stops``), for "not comparable"."""
    ev = f.evidence
    if ev is None:
        return None
    what = f"{'total' if ev.series == 'total' else ev.series} units"
    if ev.status in ("inside", "outside"):
        rows = [r for r in ev.rows if r.actual is not None]
        if not rows:
            return None
        band = f"the {ln.level('fc.level', ev.level)} band" if ev.level else "the band"

        def expected(r: Any) -> str:
            ends = (f"{ln.units('fc.p10', r.p10)} to {ln.units('fc.p90', r.p90)}, "
                    if r.p10 is not None and r.p90 is not None else "")
            return ends + (f"p50 {ln.units('fc.p50', r.p50)}" if r.p50 is not None else "")

        if len(rows) == 1:
            r = rows[0]
            return (f"Forecast check: the actual {ln.units('fc.actual', r.actual)} {what} in "
                    f"{_month(r.period)} was {ev.status} {band} the forecast expected"
                    + (f" ({x})." if (x := expected(r)) else "."))
        bits = []
        for r in rows:
            inside = r.inside if r.inside is not None else ev.status == "inside"
            bits.append(f"{_month(r.period)} {ln.units('fc.actual', r.actual)} ("
                        + ", ".join(x for x in (expected(r), "inside" if inside else "outside")
                                    if x) + ")")
        return (f"Forecast check: the actual {what} was {ev.status} {band} the forecast "
                "expected: " + "; ".join(bits) + ".")
    if ev.status == "not_comparable":
        why = where or "a source's data stops inside the period"
        return (f"Forecast check ({what}): the actual cannot be compared with the "
                f"forecast, as {why}.")
    return None


def documents_line(run: Run, found: list[Found], ln: Lines, movers: list[str]) -> str | None:
    items: list[tuple[int, str]] = []
    first_words = [m.split()[0].lower() for m in movers if m.split()]
    for f in found:
        for r in f.rows:
            ln.name(r["name"])
            ln.dates_of(r["name"], r["start"], r["end"])
            rank = 0 if any(r["name"].lower().startswith(w) for w in first_words) else 1
            items.append((rank, f"{r['name']} ({r['type']}, for {r['category']}, ran "
                                f"{r['start']} to {r['end']})"))
        for s in f.wire.sources:
            if s.id.startswith("data_note:"):
                items.append((2, f"the data note \"{s.title.split(', ', 1)[-1]}\""))
    if not items:
        return None
    unique = sorted(dict.fromkeys(items), key=lambda x: x[0])
    shown = [t for _, t in unique][:DOCS_SHOWN]
    n_promo = sum(1 for r, _ in unique if r < 2)
    n_note = len(unique) - n_promo
    counts = ", ".join(x for x in (
        f"{ln.units('docs.promotions', n_promo)} promotion{'s' if n_promo != 1 else ''}"
        if n_promo else "",
        f"{ln.units('docs.notes', n_note)} data note{'s' if n_note != 1 else ''}"
        if n_note else "") if x)
    ln.kinds["documents"] = short_documents_line(unique, ln)
    return f"Recorded at the same time ({counts}): " + "; ".join(shown) + "."


def short_documents_line(unique: list[tuple[int, str]], ln: Lines) -> str:
    """What the documents agent cited, short, for the code-written answer: "At the same
    time, 2 promotions ran (Touring-3000 Promotion, Touring-1000 Promotion) and the data note
    "..." was recorded." Names only, no dates; the counts are facts."""
    promos = [t.split(" (", 1)[0] for r, t in unique if r < 2]
    notes = [t.removeprefix("the data note ") for r, t in unique if r >= 2]
    parts = []
    if promos:
        n = len(promos)
        parts.append(f"{ln.units('docs.promotions', n)} promotion{'s' if n != 1 else ''} ran ("
                     + ", ".join(promos[:DOCS_SHOWN]) + (", ..." if n > DOCS_SHOWN else "") + ")")
    if len(notes) == 1:
        parts.append(f"the data note {notes[0]} was recorded")
    elif notes:
        parts.append(f"{ln.units('docs.notes', len(notes))} data notes were recorded ("
                     + "; ".join(notes[:DOCS_SHOWN]) + ")")
    return "At the same time, " + " and ".join(parts) + "."


def build_lines(run: Run, found: list[Found]) -> tuple[Lines, list[str]]:
    """All lines (lead first) and the lead lines alone."""
    ln = Lines(run.scope)
    ln.name(*(v for f in run.scope.filters for v in f.values))
    lead, minor = _gap_lines(run, ln)
    for x in lead:
        ln.add(x)
    ln.add(headline(run, ln))
    for x in minor:
        ln.add(x)
    sales = [f for f in found if f.wire.agent == "sales" and f.wire.status == "ok"
             and f.wire.checked]
    sales.sort(key=lambda f: (f.cut.within is not None if f.cut else True))
    for n, f in enumerate(sales):
        promo = (run.scope.additive and f.cut is not None and f.cut.within is not None
                 and f.cut.dimension == "promotion_type")
        if (line := (promotion_line if promo else mover_line)(run, f, ln, n)) is not None:
            ln.add(line)
            if not promo:
                ln.kinds.setdefault("mover", line)
    for f in found:
        if f.wire.agent == "forecast" and f.wire.checked is not False:
            if (line := forecast_line(f, ln, stops(run.gaps, run.periods))) is not None:
                ln.add(line)
                if f.evidence is not None and f.evidence.status in ("inside", "outside"):
                    ln.kinds.setdefault("forecast", line)
    from agentic_reporting.investigate.planner import movers as top_movers
    names = [m.label for m in top_movers(run, found)]
    docs = [f for f in found if f.wire.agent == "documents" and f.wire.status == "ok"
            and f.wire.checked is not False]
    if (line := documents_line(run, docs, ln, names)) is not None:
        ln.add(line)
    for f in found:
        if f.wire.agent == "relationships" and f.wire.status == "ok":
            ln.name(*(r["name"] for r in f.rows))
            ln.add(f.wire.lines[0] if f.wire.lines else "")
    bad = [f for f in found if f.wire.status in ("unchecked", "failed")]
    if bad:
        ln.add("Could not be checked: " + "; ".join(sorted({f.wire.title for f in bad})) + ".")
    if run.board.unfinished:
        ln.add("Did not finish: " + "; ".join(run.board.unfinished) + ".")
    ln.lines = [x for x in ln.lines if x]
    return ln, lead


FALLBACK_KINDS = ("mover", "forecast", "documents")


def fallback(ln: Lines) -> list[str]:
    """The code-written answer after the lead and the headline: one line per kind of
    evidence, in ``FALLBACK_KINDS`` order, each only when the run found it."""
    return [ln.kinds[k] for k in FALLBACK_KINDS if ln.kinds.get(k)]


def _years(run: Run, ln: Lines) -> list[int]:
    ys = {int(d[:4]) for d in (run.periods.a.start, run.periods.a.end, run.periods.b.start,
                               run.periods.b.end)}
    ys |= {int(y) for line in ln.lines for y in re.findall(r"\b(20\d\d)\b", line)}
    return sorted(ys)


_SIGNED = re.compile(r"\b(fell|fall|dropped|drop|declined|decline|decreased|rose|rise|grew|jumped|"
                     r"increased) by [-+\u2212](?=\d)", re.IGNORECASE)


def plain_signs(text: str) -> str:
    """"fell by -3,322,795" -> "fell by 3,322,795": the verb already gives the direction.
    Only the sign goes; the number (checked as a magnitude) stays as written."""
    return _SIGNED.sub(lambda m: f"{m.group(1)} by ", text)


def write(run: Run, found: list[Found]) -> Written:
    ln, lead = build_lines(run, found)
    years, names = _years(run, ln), sorted(ln.names)
    caps = run.caps
    rec: dict[str, Any] = {"attempts": []}
    summary, problems, chk = None, [], None
    if run.meter.remaining() <= 0:
        run.board.unfinished_add("the summary (the time limit passed)")
    else:
        system = run.pb.prompt("writer", max_sentences=caps.summary_sentences,
                               cause_words=", ".join(f'"{w}"' for w in run.pb.rules.cause_words))
        user = "\n".join([f"QUESTION: {run.question}", "LINES:", *[f"- {x}" for x in ln.lines],
                          "", "Return the summary as JSON only."])
        previous = None
        for attempt in range(2):
            content = user if not attempt else (
                user + "\n\nREPAIR: your previous summary was rejected: " + json.dumps(problems)
                + f"\nPrevious summary: {previous}\nWrite it again, fixing every problem.")

            def call(content: str = content) -> Any:
                with progress.stage("write_answer"):
                    return run.planner.complete(system=system, max_tokens=SUMMARY_TOKENS,
                                                schema=Summary,
                                                messages=[{"role": "user", "content": content}])
            resp, err, late = bounded(call, run.meter.remaining(), "investigate-writer")
            if late or isinstance(err, CapReached):
                why = "the time limit passed" if late or err.kind == "deadline" else str(err)
                run.board.unfinished_add(f"the summary ({why})")
                rec["attempts"].append({"error": why})
                break
            if err is not None or resp is None or not isinstance(resp.parsed, Summary):
                rec["attempts"].append({"error": f"{type(err).__name__}: {str(err)[:200]}"
                                        if err else "no summary returned"})
                break
            text = plain_signs(" ".join(resp.parsed.text.split()))
            with progress.stage("check"):
                chk, problems = check_text(text, ln.facts, years, names, run,
                                           max_sentences=caps.summary_sentences, lines=ln)
            rec["attempts"].append({"text": text, "problems": problems})
            if not problems:
                from agentic_reporting.chat import with_separators
                fixed = with_separators(text, years, names)
                if fixed != text and check_text(fixed, ln.facts, years, names, run,
                                                lines=ln)[1]:
                    fixed = text
                summary = fixed
                break
            previous = text
    if summary is not None:          # code drops a model sentence that repeats the headline
        filters = {v for f in run.scope.filters for v in f.values}
        summary, dropped = drop_headline_repeats(summary, ln, years, names, filters)
        if dropped:
            rec["dropped_repeats"] = dropped
        if not summary:
            rec["all_sentences_repeated_the_headline"] = True
            summary = None
    verdict = ln.kinds.get("forecast")       # comparable only: code says it, exactly once
    if summary is not None and verdict:
        summary, dropped = drop_forecast_sentences(summary)
        if dropped:
            rec["dropped_forecast_sentences"] = dropped
        if not summary:
            rec["all_sentences_spoke_of_the_forecast"] = True
            summary = None
    head = headline(run, Lines(run.scope))      # code's first sentence, in every answer
    if summary is not None:
        text, mode = " ".join([*lead, head, summary, *([verdict] if verdict else [])]), "model"
        if verdict:
            rec["code_lines_after_summary"] = ["forecast"]
    else:
        text, mode = " ".join([*lead, head, *fallback(ln)]), "code"
    chk, final_problems = check_text(text, ln.facts, years, names, run, lines=ln)
    return Written(text=text, answer_mode=mode, lines=ln.lines, lead=lead, facts=ln.facts,
                   check=summary_of(chk, final_problems), record=rec)
