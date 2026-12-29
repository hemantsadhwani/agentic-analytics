"""The two periods of an investigation, from the question's words, by code. No model.

    resolve("Why did total sales fall in December 2013?", db)
    # PeriodPair(a=2013-11-01..2013-11-30, b=2013-12-01..2013-12-31, relation="previous_period")

The product's own time rules do the reading (``timeframe.resolve`` and ``resolve_two``,
anchored on the data's last complete date, as ``chat`` anchors every answer). On top of them:

* two named periods ("between Q2 and Q3 2013") are those two; a year written once is shared
  ("Q2 and Q3 2013" is Q2 2013 and Q3 2013), and "May to June 2013" reads as two periods;
* "vs last year" wording is the same dates a year earlier; "vs the previous month" the month
  before (the product's ``resolve_two`` rules);
* one named period is compared with the period just before it, of the same length: a month
  with the month before, a quarter with the quarter before, a year with the year before, a
  run of days with as many days before it;
* no period named, or "and last year" (the same dates, or the whole year?): an ``AskBack``.
  Never a guess.

Period A is always the earlier one.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

from agentic_reporting.agents.investigation.plan import AskBack, Grain, Period, PeriodPair, Relation
from agentic_reporting.agents.sales_chat.timeframe import (
    MONTHS,
    TimeRange,
    TwoRanges,
    resolve_two,
    shift_range,
)
from agentic_reporting.agents.sales_chat.timeframe import resolve as resolve_one
from agentic_reporting.data.schema_graph import DEFAULT_METRICS

_NAMES = "|".join(sorted(MONTHS, key=len, reverse=True))
_PART = rf"(?:q[1-4]|{_NAMES})"
# "q2 and q3 2013", "may to june 2013": the first part borrows the year written after the second.
_SHARED_YEAR_RE = re.compile(
    rf"\b({_PART})\s+(and|to|through|until|vs\.?|versus|against)\s+({_PART})\s+(20\d\d)\b")
# "may 2013 to june 2013": a range word between two dated periods reads as "and".
_RANGE_RE = re.compile(rf"\b({_PART}\s+20\d\d)\s+(?:to|through|until)\s+({_PART}\s+20\d\d)\b")
_RELATION: dict[str, Relation] = {"previous_period": "previous_period",
                                  "year_earlier": "year_earlier", "separate": "named"}
_ROLLING_RE = re.compile(r"^rolling (\d+) (day|week|month|quarter|year)")
_UNIT_MONTHS = {"month": 1, "quarter": 3, "year": 12}


def expand(question: str) -> str:
    """The question with shared years written out and range words made "and"."""
    q = " ".join(question.lower().split())
    q = _SHARED_YEAR_RE.sub(lambda m: f"{m.group(1)} {m.group(4)} {m.group(2)} {m.group(3)} "
                                      f"{m.group(4)}", q)
    return _RANGE_RE.sub(r"\1 and \2", q)


def _step(tr: TimeRange) -> tuple[Grain, int | None]:
    """The grain of a resolved range and how many months back the period before it starts
    (None: move back by the range's length in days). Read from the time rule that made it."""
    rule = tr.rule
    if m := _ROLLING_RE.match(rule):
        n, unit = int(m.group(1)), m.group(2)
        if unit in _UNIT_MONTHS:
            return ("custom" if n > 1 else unit), n * _UNIT_MONTHS[unit]  # type: ignore[return-value]
    for unit, n in _UNIT_MONTHS.items():
        if f"calendar {unit}" in rule:
            years = int(tr.end[:4]) - int(tr.start[:4]) + 1 if unit == "year" else 1
            return ("custom" if years > 1 else unit), n * years  # type: ignore[return-value]
    days = (date.fromisoformat(tr.end) - date.fromisoformat(tr.start)).days + 1
    return ("day" if days == 1 else "week" if days == 7 else "custom"), None


def grain_of(tr: TimeRange) -> Grain:
    return _step(tr)[0]


def before(tr: TimeRange) -> TimeRange:
    """The period just before ``tr``, of the same length: a calendar month, quarter or year
    (whole or to date) moves back by its months (the same dates, as the product's "vs the
    previous month" rule); a run of days moves back by its number of days."""
    _, months = _step(tr)
    if months is not None:
        unit = {1: "month", 3: "quarter", 12: "year"}.get(months, f"{months} months")
        return shift_range(tr, months, f"the {unit} before", f"moved back {months} month(s)")
    s, e = date.fromisoformat(tr.start), date.fromisoformat(tr.end)
    days = (e - s).days + 1
    return TimeRange((s - timedelta(days=days)).isoformat(), (s - timedelta(days=1)).isoformat(),
                     f"the {days} days before", f"moved back {days} day(s)")


def _period(tr: TimeRange, grain: Grain | None = None) -> Period:
    return Period(label=tr.label, start=tr.start, end=tr.end, grain=grain or grain_of(tr))


def anchor_of(db: str | Path, metric: str, metrics_path: str | Path = DEFAULT_METRICS
              ) -> date | None:
    """The data's last complete date for ``metric`` (the earliest of its sources' last dates),
    the same anchor ``chat`` resolves relative dates from."""
    from agentic_reporting.agents.sales_chat.chat import knowledge, last_dates
    g, _ = knowledge(db, metrics_path)
    col = g.nodes[f"metric:{metric}"].get("time_column")
    if not col:
        return None
    last = last_dates(db, col, g)
    return min(last.values()) if last else None


def resolve_at(question: str, anchor: date) -> PeriodPair | AskBack:
    """The two periods in ``question`` (value names already removed), anchored on ``anchor``."""
    q = expand(question)
    two: TwoRanges | None = resolve_two(q, anchor)
    if two is not None and two.relation == "ambiguous":
        y = two.whole_year.phrase if two.whole_year else ""
        return AskBack(reason="ambiguous_period",
                       text=f"Do you mean the same dates last year ({two.second.label}), or the "
                            f"whole of {y}?",
                       options=[{"label": f"the same dates last year ({two.second.label})",
                                 "rephrase": "vs the same period last year"},
                                {"label": f"the whole of {y}", "rephrase": f"and {y}"}])
    if two is not None:
        late, early = two.primary, two.second
        if early.start > late.start:
            late, early = early, late
        same = two.relation != "separate"     # the earlier one is the later one moved back
        line = (f"'{two.words}' read as {late.label}, {two.rule}" if same else
                f"'{two.words}' read as two named periods: {early.label}, then {late.label}")
        return PeriodPair(a=_period(early, grain_of(late) if same else None), b=_period(late),
                          relation=_RELATION[two.relation], understood=line)
    one = resolve_one(q, anchor)
    if one is None:
        return AskBack(reason="no_period",
                       text="Which period should I explain? Name it, for example "
                            "'in December 2013' or 'between Q2 and Q3 2013'.")
    prev = before(one)
    return PeriodPair(a=_period(prev, grain_of(one)), b=_period(one), relation="previous_period",
                      understood=f"'{one.phrase}' read as {one.label} ({one.rule}), compared "
                                 f"with {prev.phrase} it ({prev.label})")


def resolve(question: str, db: str | Path, metric: str = "total_sales", *,
            metrics_path: str | Path = DEFAULT_METRICS) -> PeriodPair | AskBack:
    """The two periods of ``question`` for ``metric`` in ``db``, or an ask-back."""
    from agentic_reporting.agents.sales_chat.chat import _without_spans, knowledge
    _, idx = knowledge(db, metrics_path)
    rest = _without_spans(question, [(m.start, m.end) for m in idx.match(question)])
    anchor = anchor_of(db, metric, metrics_path)
    if anchor is None:
        return AskBack(reason="no_period", text=f"{metric} has no dates, so it cannot be "
                                                "compared across periods.")
    return resolve_at(rest, anchor)
