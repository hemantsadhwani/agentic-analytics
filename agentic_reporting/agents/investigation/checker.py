"""The investigation's checker. Code only: no model, ever (the same rule as ``check.py``).

Two jobs:

1. **Each finding against its own rows** (``check_finding``):
   * a sales cut: its members (and the folded others) add up to its totals in both periods,
     each share is the member's change over the total change, recomputed, and a cut that is
     not a drill-down has the scope's own totals;
   * a forecast: the verdict recomputed from the band when the band is there; the actual
     compared with the warehouse's units when the scope is in units and complete;
   * documents: every cited promotion read again from the warehouse and the counting rule
     (dates, channel) applied again;
   * relationships: nothing numeric to check (``checked`` stays None).
   A finding that fails is ``unchecked`` and the writer may not use its numbers. A failed
   finding a model picked (a sales cut) earns ONE retry of its task with the problem quoted.

2. **The final text** (``check_text``): ``check.check_section`` with the facts of the lines
   the text was written from, plus the cause-word rule (``cause_problems``, modelled on
   ``forecast_chat.hedge_problems``): the words come from the playbook's ``rules.yaml``.
   A forecast band's level ("the 80% band") is a level, not a change, even after "fell"
   (``band_level_problems``): it must equal the level the forecast lines state (fact
   ``fc.level``, from the forecasting contract); then the number check does not read it again.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from agentic_reporting.agents.investigation.cuts import _adds_up
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import Found
from agentic_reporting.core import progress
from agentic_reporting.core.check import CheckResult, RowText, check_section

SHARE_TOL = 1e-6
_SENTENCE_RE = re.compile(r"[.!?](?=\s|$)")


def _close(x: float | None, y: float | None, tol: float) -> bool:
    if x is None or y is None:
        return x is None and y is None
    return abs(x - y) <= tol


def check_cut(f: Found, run: Run) -> tuple[bool | None, str]:
    c = f.cut
    if c is None:
        return None, ""
    if c.status == "inconsistent":
        return False, c.note or "the parts do not add up to the total"
    if c.status != "ok":
        return None, ""
    if not run.scope.additive:
        return True, ""
    parts = [*c.members, *([c.others] if c.others else [])]
    ok, sums = _adds_up(parts, c.total_a or 0, c.total_b or 0)
    if not ok:
        return False, f"the parts do not add up: {sums}"
    for m in parts:
        want = (m.change / c.change) if (m.change is not None and c.change) else None
        if not _close(m.share, want, SHARE_TOL):
            return False, f"the share of {m.label} does not match its change"
    if c.within is None:
        t = run.total
        tol = 0.005 * (len(parts) + 1) + 1e-6
        if not (_close(c.total_a, t.total_a, tol) and _close(c.total_b, t.total_b, tol)):
            return False, "the cut's totals are not the scope's totals"
    return True, ""


def check_forecast(f: Found, run: Run) -> tuple[bool | None, str]:
    ev = f.evidence
    if ev is None or ev.status in ("no_record", "not_comparable"):
        return None, ""
    banded = [r for r in ev.rows if None not in (r.p10, r.p90, r.actual)]
    if banded and len(banded) == len(ev.rows):
        calc = "inside" if all(r.p10 <= r.actual <= r.p90 for r in banded) else "outside"  # type: ignore[operator]
        if calc != ev.status:
            return False, f"the band says {calc}, the verdict says {ev.status}"
    if run.scope.metric == "total_units" and not run.completeness.incomplete:
        from agentic_reporting.agents.investigation.cuts import value
        from agentic_reporting.agents.investigation.forecast_evidence import month_period
        for r in ev.rows:
            if r.actual is None:
                continue
            with progress.reporting(None):          # SQL compiled by code: no inner stages
                got = value(run.scope, month_period(r.period), run.db)
            if got is None or abs(got - r.actual) > max(0.5, 0.005 * abs(got)):
                return False, (f"{r.period}: the forecast store's actual differs from the "
                               "warehouse's units")
    return True, ""


def check_documents(f: Found, run: Run) -> tuple[bool | None, str]:
    if f.wire.status != "ok":
        return None, ""
    from agentic_reporting.agents.investigation.agents import promotion_counts, promotion_rows, scope_channel
    names = [r["name"] for r in f.rows]
    fresh = promotion_rows(run.db, names)
    channel = scope_channel(run)
    for n in names:
        row = fresh.get(n)
        if row is None:
            return False, f"promotion {n} is not in the warehouse"
        ok, why = promotion_counts(row, run, channel)
        if not ok:
            return False, f"promotion {n} does not count: {why}"
    return True, ""


def check_finding(f: Found, run: Run) -> None:
    """Set ``f.wire.checked`` (and ``status`` / ``note`` when it fails)."""
    agent = f.wire.agent
    verdict, why = ((check_cut if agent == "sales" else check_forecast if agent == "forecast"
                     else check_documents if agent == "documents" else (lambda *_: (None, "")))
                    (f, run))
    f.wire.checked = verdict
    if verdict is False:
        if f.wire.status == "ok":
            f.wire.status = "unchecked"
        f.wire.note = (f"{f.wire.note} Not checked: {why}." if f.wire.note else
                       f"Not checked: {why}.").strip()


def needs_retry(found: list[Found]) -> list[str]:
    """The problems of a task's findings that a retry could fix (a model picked them)."""
    return [f"{f.wire.title}: {f.wire.note or f.wire.status}" for f in found
            if f.retryable and f.wire.status in ("failed", "unchecked")]


# --- the final text ----------------------------------------------------------------------------

def cause_problems(text: str, words: list[str]) -> list[str]:
    """Cause words in ``text`` (whole words, any case): the answer never states a cause."""
    found = [w for w in words if re.search(rf"(?i)\b{re.escape(w)}\b", text)]
    return [f"do not state a cause: remove the word '{w}' (say 'accounts for', 'at the same "
            "time' or 'coincided with')" for w in found]


def sentences(text: str) -> int:
    return len([s for s in _SENTENCE_RE.split(text.strip()) if s.strip()])


# --- attribution: a figure next to its own name; "moved the other way" only of a part that did ---

# Every wording of "this part moved against the whole change" that the rule checks: a plain
# list, one family per line (15 Dec 2026: "moving the other way" passed when only "moved the
# other way" was listed).
_WHOLE = (r"(?:overall\s+|whole\s+|total\s+)?(?:fall|rise|trend|total|drop|decline|increase|"
          r"decrease|change|direction|movement)")
DIRECTION_PHRASES = (
    r"(?:move|moves|moved|moving)\s+(?:in\s+)?the\s+other\s+way",
    r"(?:go|goes|went|going|gone)\s+the\s+other\s+way",
    r"(?:run|runs|ran|running)\s+the\s+other\s+way",
    r"(?:in\s+)?the\s+other\s+direction",
    r"(?:in\s+)?(?:the\s+|an\s+)?opposite\s+direction",
    r"(?:in\s+)?the\s+opposite\s+way",
    r"(?:in\s+)?the\s+reverse\s+direction",
    r"(?:buck|bucks|bucked|bucking)\s+the\s+" + _WHOLE,
    r"(?:run|runs|ran|running|went|going)\s+counter\s+to",
    r"counter\s+to\s+the\s+" + _WHOLE,
    r"contrary\s+to\s+the\s+" + _WHOLE,
    r"against\s+the\s+" + _WHOLE,
    r"(?:partly\s+|partially\s+)?offset(?:s|ting)?(?P<by>\s+by)?",
)
DIRECTION_PHRASE_RE = re.compile(r"(?i)\b(?:" + "|".join(DIRECTION_PHRASES) + r")\b")
ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


def _bounds(text: str, at: int) -> tuple[int, int]:
    """The sentence around ``at``: (start, end)."""
    left = max((m.end() for m in _SENTENCE_RE.finditer(text, 0, at)), default=0)
    m = _SENTENCE_RE.search(text, at)
    return left, (m.end() if m else len(text))


def _spans(text: str, names: set[str]) -> list[tuple[int, int, str]]:
    """Where each name stands in ``text``, longest first, never inside a longer one ("Bikes"
    is not found inside "Touring Bikes"). Case is ignored."""
    out: list[tuple[int, int, str]] = []
    for n in sorted({x for x in names if x}, key=len, reverse=True):
        for m in re.finditer(r"(?<!\w)" + re.escape(n) + r"(?!\w)", text, re.IGNORECASE):
            if not any(a < m.end() and m.start() < b for a, b, _ in out):
                out.append((m.start(), m.end(), n))
    return sorted(out)


def _said(names: set[str]) -> str:
    return " or ".join(sorted(names))


INSIDE_RE = re.compile(r"(?i)\b(?:within|inside)\s+")


def _basis_problems(text: str, ln: Any, years: list[int], names: list[str]) -> list[str]:
    """(c) A sentence about the inside of a mover ("within Reseller", "inside Touring Bikes")
    may carry only shares of THAT mover's own change: a share of the whole change, or of
    another mover's change, there reads as the wrong basis. X's own share of the whole change
    is about X, not inside it, and passes ("Bikes accounts for 68.8% of the rise, with Touring
    Bikes up 2,146,858 inside Bikes")."""
    from agentic_reporting.agents.investigation.lines import possessive
    from agentic_reporting.core.check import matches, scan
    bases = getattr(ln, "bases", {})
    insides = getattr(ln, "insides", set())
    if not bases or not insides:
        return []
    out: list[str] = []
    hits = scan(text, ln.facts, years, names=names)
    for m in INSIDE_RE.finditer(text):
        x = next((n for n in sorted(insides, key=len, reverse=True)
                  if text[m.end():m.end() + len(n)].lower() == n.lower()), None)
        if x is None:
            continue
        s, e = _bounds(text, m.start())
        for h in hits:
            if not s <= h.start < e or h.fact_key is None:
                continue
            keys = [k for k, v in ln.facts.items() if matches(h.cands, v)]
            if not keys or any(k not in bases for k in keys) or any(bases[k] == x for k in keys):
                continue
            if any(x in ln.owners.get(k, set()) for k in keys):     # X's own share: about X
                continue
            of = sorted({"the whole change" if bases[k] == "whole"
                         else f"{possessive(bases[k])} change" for k in keys})
            out.append(f"{h.token} is a share of {' or '.join(of)}, not of {possessive(x)} "
                       f"change: in a sentence about inside {x}, give the shares of "
                       f"{possessive(x)} own change")
    return list(dict.fromkeys(out))


def attribution_problems(text: str, ln: Any, years: list[int], names: list[str]
                         ) -> list[str]:
    """Code, no model. (a) A figure that belongs to named parts only (a member's value, change
    or share; a promotion's dates) needs one of those names in its sentence; a figure that is
    also a total (or a like-for-like total, a count, a gap) needs none. (b) "moved the other way"
    (every wording in ``DIRECTION_PHRASES``: "moving the other way", "went the other way", "in
    the other direction", "bucked the fall", "ran counter to", "against the ...", "offset" and
    the rest) must describe a part that moved
    against the whole change: the nearest part named before the phrase in its sentence ("offset
    by X": the part after it)."""
    every = set(ln.names) | set(ln.members) | {n for o in ln.owners.values() for n in o} | {
        n for o in ln.date_owners.values() for n in o}
    problems = _figure_problems(text, ln, years, names, every)
    problems += _date_problems(text, ln, every)
    problems += _basis_problems(text, ln, years, names)
    problems += _direction_problems(text, ln)
    return problems


def _figure_problems(text: str, ln: Any, years: list[int], names: list[str],
                     every: set[str]) -> list[str]:
    """(a) for numbers: a figure owned by named parts only, in a sentence that names none of
    them (``every``: all the names a sentence may hold)."""
    from agentic_reporting.core.check import matches, scan
    facts, owners = ln.facts, ln.owners
    problems: list[str] = []
    for h in scan(text, facts, years, names=names):
        if h.fact_key is None:
            continue
        keys = [k for k, v in facts.items() if matches(h.cands, v)]
        if not keys or any(k not in owners for k in keys):
            continue
        own = set().union(*(owners[k] for k in keys))
        s, e = _bounds(text, h.start)
        here = {n for _, _, n in _spans(text[s:e], every)}
        if not own & here:
            problems.append(f"{h.token} is the figure of {_said(own)}, not of "
                            f"{_said(here) if here else 'the sentence it is in'}: write it next "
                            f"to {_said(own)}, in the same sentence")
    return problems


def _date_problems(text: str, ln: Any, every: set[str]) -> list[str]:
    """(a) for dates: a promotion's date in a sentence that does not name the promotion (a
    date some line states without its owner is not bound to it)."""
    problems: list[str] = []
    for m in ISO_DATE_RE.finditer(text):
        own = ln.date_owners.get(m.group(0))
        if not own or any(m.group(0) in line and not any(o in line for o in own)
                          for line in ln.lines):
            continue
        s, e = _bounds(text, m.start())
        here = {n for _, _, n in _spans(text[s:e], every)}
        if not own & here:
            problems.append(f"{m.group(0)} is a date of {_said(own)}: name it in the same "
                            "sentence")
    return problems


def _direction_problems(text: str, ln: Any) -> list[str]:
    """(b) "moved the other way" said of a part that did not (``ln.against``)."""
    others = sorted(ln.against)
    problems: list[str] = []
    for m in DIRECTION_PHRASE_RE.finditer(text):
        who = _direction_subject(text, m, set(ln.members))
        if who is not None and who in ln.against:
            continue
        phrase = " ".join(m.group(0).split())
        if others:
            problems.append(f"'{phrase}' is said of {who or 'no named part'}, but only "
                            f"{', '.join(others)} moved the other way: say it only right "
                            f"after {', '.join(others)}")
        else:
            problems.append(f"'{phrase}' is said of {who or 'no named part'}, but no part "
                            "moved the other way: do not say it")
    return problems


def _direction_subject(text: str, m: re.Match[str], members: set[str]) -> str | None:
    """The part a direction phrase is said of: the nearest part named before it in its
    sentence ("offset by X": the first part after it)."""
    s, e = _bounds(text, m.start())
    parts = _spans(text[s:e], members)
    if m.group("by"):
        after = [x for x in parts if x[0] >= m.end() - s]
        return after[0][2] if after else None
    before = [x for x in parts if x[1] <= m.start() - s]
    return before[-1][2] if before else None


RATIO_SUM_RE = re.compile(r"(?i)\b(?:account(?:s|ed|ing)?\s+for|share\s+of|"
                          r"of\s+the\s+(?:whole\s+|total\s+)?(?:rise|fall|change|drop|"
                          r"decline|increase|decrease))\b")


def ratio_problems(text: str) -> list[str]:
    """A percent metric: a part's change in points is not a part of the total change, so the
    text may not say a part "accounts for" it or give a share of it (case i12)."""
    return [f"'{' '.join(m.group(0).split())}': the metric is a percent, so no part accounts "
            "for a share of its change; give each part's change in points next to its name"
            for m in RATIO_SUM_RE.finditer(text)]


HEADLINE_KEYS = ("total.a", "total.b", "total.change", "total.pct")
EVIDENCE_RE = re.compile(r"(?i)\b(?:data\s+notes?|promotions?|forecast\w*|discount\w*)\b")


def drop_headline_repeats(text: str, ln: Any, years: list[int], names: list[str],
                          filters: set[str]) -> tuple[str, list[str]]:
    """Code, after the summary passed its checks: drop each model sentence that repeats the
    code headline, i.e. (a) carries no number other than the headline's own (either total, the
    change, the percent, in any rounding the number check accepts) AND (b) names no part (no
    member, promotion, data note or forecast). Returns ``(kept text, dropped sentences)``."""
    from agentic_reporting.core.check import matches, scan
    parts = ((set(ln.names) - filters) | set(ln.members)
             | {n for o in ln.owners.values() for n in o}
             | {n for o in ln.date_owners.values() for n in o})
    kept, dropped = [], []
    for sent in [x for x in re.split(r"(?<=[.!?])\s+", text.strip()) if x.strip()]:
        own = True
        for h in scan(sent, ln.facts, years, names=names):
            keys = [k for k, v in ln.facts.items() if matches(h.cands, v)] if h.cands else []
            if not any(k in HEADLINE_KEYS for k in keys):
                own = False
                break
        named = bool(_spans(sent, parts)) or bool(EVIDENCE_RE.search(sent))
        (dropped if own and not named else kept).append(sent)
    return " ".join(kept), dropped


FORECAST_RE = re.compile(r"(?i)\b(?:forecast\w*|band|p10|p50|p90)\b")


def drop_forecast_sentences(text: str) -> tuple[str, list[str]]:
    """Code, after the summary passed its checks, when the forecast is comparable: drop each
    model sentence that speaks of the forecast or its band (``FORECAST_RE``). The verdict is
    code's own line (``writer.forecast_line``), added once after the summary, so it never
    depends on the model choosing to say it. Returns ``(kept text, dropped sentences)``."""
    kept, dropped = [], []
    for sent in [x for x in re.split(r"(?<=[.!?])\s+", text.strip()) if x.strip()]:
        (dropped if FORECAST_RE.search(sent) else kept).append(sent)
    return " ".join(kept), dropped


BAND_RE = re.compile(r"(?i)\b(?P<num>\d+(?:\.\d+)?)\s?%(?=\s+(?:forecast\s+|prediction\s+)?"
                     r"(?:band|range|interval)\b)")


def band_level_problems(text: str, facts: dict[str, float]) -> tuple[str, list[str]]:
    """``(text with each matching band level masked, problems)``. "the 80% band" is the
    forecast band's coverage, a level: the number check would read "fell outside the 80%
    band" as a fall of 80%. A level equal to a ``fc.level`` fact is masked (it was checked
    here); any other level stays in the text (the number check rejects it) and is named."""
    levels = {float(v) for k, v in facts.items() if k.split("~")[0] == "fc.level"}
    out, problems = list(text), []
    for m in BAND_RE.finditer(text):
        if float(m.group("num")) in levels:
            out[m.start("num"):m.end()] = " " * (m.end() - m.start("num"))
        else:
            want = ", ".join(f"{v:g}%" for v in sorted(levels)) or "no band level"
            problems.append(f"band level not in the lines: {m.group(0)} (the lines say {want})")
    return "".join(out), problems


@dataclass(frozen=True)
class KnownFacts:
    """What the number check knows: the lines' facts, the years in play and the names a number
    may stand next to."""
    facts: dict[str, float]
    years: list[int]
    names: list[str]


def check_text(text: str, known: KnownFacts, run: Run, *, max_sentences: int | None = None,
               lines: Any = None) -> tuple[CheckResult, list[str]]:
    """The number check (facts of the lines) plus the cause words and the length; with
    ``lines`` (the writer's ``Lines``), the attribution check too. A band level the lines
    state is checked by ``band_level_problems`` and masked from the number check."""
    facts, years, names = known.facts, known.years, known.names
    masked, band = band_level_problems(text, facts)
    chk = check_section(masked, facts, years, None, RowText(names=names))
    problems = [f"number not in the lines: {t}" for t in chk.unsupported] + band
    problems += cause_problems(text, run.pb.rules.cause_words)
    if lines is not None:
        problems += attribution_problems(masked, lines, years, names)
    if not run.scope.additive:
        problems += ratio_problems(text)
    if max_sentences is not None and sentences(text) > max_sentences:
        problems.append(f"{sentences(text)} sentences: at most {max_sentences}")
    return chk, problems


def summary_of(chk: CheckResult, problems: list[str]) -> dict[str, Any]:
    d = chk.to_dict()
    d["ok"] = not problems
    d["problems"] = problems
    return d
