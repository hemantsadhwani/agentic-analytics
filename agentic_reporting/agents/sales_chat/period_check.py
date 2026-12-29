"""The period check for two-period answers: is each value said for the period it belongs to?

    comparison = PeriodComparison("total_sales", primary, second, years)
    problems = period_problems(text, facts, comparison, cited, names)

The number checker (``check.py``) proves that every number in a sentence is a number the query
returned. It does not read which period the sentence gives it to. In a comparison the table
holds each value twice over, ``total_sales`` (the period asked about) and
``total_sales_earlier`` (the period compared with), so a model can write

    "Internet sales were 1,246,240.5 in Q3 2013, up from 1,371,596.0 in Q2 2013."

with both values right and both on the wrong period, and every check passes (ADR-0034,
defect c). This module is the missing check. No model: patterns and distances.

What it reads. Each number in the text is given its column by its value (the cited fact keys
first). A value that fits both columns of a row says nothing and is skipped. Words that name
the earlier period are *markers*: general ones ("earlier", "previous", "prior", "before",
"ago", "last year") and the earlier period's own name where it differs from the other
period's ("2012", "Q2", "June"). The asked period has only its own name ("2013", "Q3", "July").

Three rules, per sentence (a ``;`` ends a sentence too):

1. an earlier value needs an earlier marker in its sentence, else it reads as the asked
   period's value;
2. a sentence that names the earlier period and holds only asked-period values (no earlier
   value, no change) gives those values to the wrong period;
3. each marker belongs to the number nearest to it. An earlier marker nearest to an
   asked-period value, or the asked period's name nearest to an earlier value, is a swap.

A problem is a reason to repair the sentence once and then to use the code-written lines
(``chat/model_sentence.py``): the reader never sees a sentence that failed. The rules can fail a
correct sentence with unusual word order; the price is a plainer answer, never a wrong one.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from agentic_reporting.core.check import SENTENCE_END_RE, Hit, matches, scan

EARLIER_RE = re.compile(
    r"(?i)\b(?:earlier|previous(?:ly)?|prior|preceding|before|ago"
    r"|last\s+(?:year|quarter|month|week|period)|year[- ]ago)\b")
_QUARTER_WORDS = {1: "first", 2: "second", 3: "third", 4: "fourth"}


def period_names(start: str, end: str) -> set[str]:
    """The names a sentence can give a date range: its year, its quarter, its month. Lower
    case. Only what the whole range lies inside: January to March 2013 has no month name."""
    a, b = date.fromisoformat(start[:10]), date.fromisoformat(end[:10])
    out: set[str] = set()
    if a.year != b.year:
        return out
    out.add(str(a.year))
    qa, qb = (a.month - 1) // 3 + 1, (b.month - 1) // 3 + 1
    if qa == qb:
        out |= {f"q{qa}", f"{_QUARTER_WORDS[qa]} quarter"}
    if a.month == b.month:
        out.add(calendar.month_name[a.month].lower())
    return out


def _name_re(names: set[str]) -> re.Pattern[str] | None:
    if not names:
        return None
    return re.compile(r"(?i)(?<![\w-])(?:" + "|".join(
        re.escape(n).replace(r"\ ", r"\s+") for n in sorted(names, key=len, reverse=True))
        + r")(?![\w-])")


def _sentences(text: str) -> list[tuple[int, int]]:
    cuts = sorted({m.end() for m in SENTENCE_END_RE.finditer(text)}
                  | {m.end() for m in re.finditer(r";", text)} | {len(text)})
    out, left = [], 0
    for c in cuts:
        if c > left:
            out.append((left, c))
            left = c
    return out


def _gap(mark: tuple[int, int], hit: Hit) -> int:
    return hit.start - mark[1] if hit.start >= mark[1] else max(0, mark[0] - hit.end)


@dataclass(frozen=True)
class PeriodComparison:
    """A compared answer: its metric, the asked period and the earlier one (``TimeRange``:
    ``start``, ``end``, ``label``), and the years the answer may write as dates."""
    metric: str
    primary: Any
    second: Any
    years: list[int] | None = None


@dataclass(frozen=True)
class _Mark:
    """Words in a sentence that name a period: ``side`` is "now" or "then"."""
    span: tuple[int, int]
    side: str
    word: str


def _value_kind(h: Hit, facts: dict[str, Any], metric: str) -> str:
    """Which period a number's value belongs to: now, then, either, change or other."""
    if not h.fact_key or not h.cands:
        return "other"
    keys = [k for k, v in facts.items() if isinstance(v, (int, float)) and matches(h.cands, v)]
    now = any(k.startswith(f"{metric}[") for k in keys)
    then = any(k.startswith(f"{metric}_earlier[") for k in keys)
    if now and then:
        return "either"                  # the same value in both periods: nothing to swap
    if now:
        return "now"
    if then:
        return "then"
    return "change" if h.fact_key.startswith("change") else "other"


def _marks(sent: str, left: int, now_re: re.Pattern[str] | None,
           then_re: re.Pattern[str] | None) -> list[_Mark]:
    """The earlier-period words, then the earlier period's names, then the asked period's."""
    found = [(m, "then") for m in EARLIER_RE.finditer(sent)]
    if then_re:
        found += [(m, "then") for m in then_re.finditer(sent)]
    if now_re:
        found += [(m, "now") for m in now_re.finditer(sent)]
    return [_Mark((left + m.start(), left + m.end()), side, m.group(0)) for m, side in found]


def _swap_problems(in_sent: list[tuple[Hit, str]], marks: list[_Mark],
                   comparison: PeriodComparison) -> list[str]:
    """Rule 3: each marker belongs to the number nearest to it."""
    problems = []
    near = [h for h, k in in_sent if k in ("now", "then", "change")]
    for mark in marks:
        h = min(near, key=lambda x, span=mark.span: _gap(span, x))
        k = next(k for hh, k in in_sent if hh is h)
        if k in ("now", "then") and k != mark.side:
            which = comparison.second.label if k == "then" else comparison.primary.label
            problems.append(f"'{mark.word}' stands next to {h.token}, which is the value "
                            f"for {which}")
    return problems


def _sentence_problems(in_sent: list[tuple[Hit, str]], marks: list[_Mark],
                       comparison: PeriodComparison) -> list[str]:
    """The three rules on one sentence: its numbers (with their kinds) and its period words."""
    problems = []
    nows = [h for h, k in in_sent if k == "now"]
    thens = [h for h, k in in_sent if k == "then"]
    changes = [h for h, k in in_sent if k == "change"]
    then_marks = [m for m in marks if m.side == "then"]
    for h in thens:                                                           # rule 1
        if not then_marks:
            problems.append(f"{h.token} is the value for {comparison.second.label}, but its "
                            "sentence does not say it is the earlier period's")
    if then_marks and nows and not thens and not changes:                     # rule 2
        problems.append(f"'{then_marks[0].word}' names the earlier period, but "
                        f"{nows[0].token} is the value for {comparison.primary.label}")
    if nows and thens:                                                        # rule 3
        problems += _swap_problems(in_sent, marks, comparison)
    return problems


def period_problems(text: str, facts: dict[str, Any], comparison: PeriodComparison,
                    cited: list[str] | None = None, names: list[str] | None = None) -> list[str]:
    """Sentences that give a value to the wrong period. ``facts`` are the combined table's."""
    metric, primary, second = comparison.metric, comparison.primary, comparison.second
    if not any(k.startswith(f"{metric}_earlier[") for k in facts):
        return []
    then_only = period_names(second.start, second.end) - period_names(primary.start, primary.end)
    now_only = period_names(primary.start, primary.end) - period_names(second.start, second.end)
    then_re, now_re = _name_re(then_only), _name_re(now_only)
    # Years are not checked as numbers, so they are still in the text for the name patterns.
    hits = scan(text, facts, comparison.years, prefer=cited, names=names)
    problems: list[str] = []
    for left, right in _sentences(text):
        in_sent = [(h, _value_kind(h, facts, metric)) for h in hits if left <= h.start < right]
        marks = _marks(text[left:right], left, now_re, then_re)
        problems += _sentence_problems(in_sent, marks, comparison)
    return list(dict.fromkeys(problems))
