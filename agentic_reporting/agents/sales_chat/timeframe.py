"""Time words → an exact date range, anchored on the data, not on today. No LLM.

    resolve("sales in the last 10 days", anchor=date(2014, 1, 28))
    # → TimeRange(start='2014-01-19', end='2014-01-28', phrase='last 10 days', ...)

**Why anchor on the data.** A warehouse is loaded up to some date (``data_as_of``: the latest
date in the metric's time column). "Last 10 days" asked of a sample that ends in January 2014
must mean the 10 days ending on that date, not the 10 days before today, which would return
nothing. The answer always states the range it used, so a stale warehouse is visible.

**Why resolve in code.** Date arithmetic is where models slip (off-by-one ranges, the wrong
quarter). Resolved here, the SQL writer is told the exact dates and the SQL is checked to
contain them.

Rules (documented, tested; a phrase not listed is left to the SQL writer with the anchor):

* ``last|past|previous|trailing N days`` → the N days ending on the anchor, inclusive;
  ``N weeks`` → 7·N days; ``N months`` → the N calendar months ending with the anchor's
  month; ``N years`` → the N calendar years ending with the anchor's year.
* ``last|latest|this|current week`` → the 7 days ending on the anchor; ``... month``,
  ``quarter``, ``year`` → that calendar period of the anchor, up to the anchor (so "last month"
  is the latest month in the data, possibly partial, and the answer says so).
* ``previous|prior month|quarter|year`` → the full calendar period before the anchor's.
* ``today`` / ``yesterday`` → the anchor day / the day before.
* ``Q3 2013`` / ``2013 Q3``; ``January 2013`` / ``Jan 2013``; a bare year ``2013``;
  several years ("2012 and 2013") → from the first to the last, whole years.

**Two periods in one question** (``resolve_two``; ADR-0015). The first rule that matches wins:

1. ``year_earlier``: a period plus "vs / versus / compared with / compared to / against last
   year", "vs (or and) the same period|month|quarter last year", "year on year", "year over year",
   "yoy", "a year ago", "a year earlier". The second range is the first one moved back 12
   months.
2. ``previous_period``: "vs / compared with the previous|prior|last month|quarter", "month on
   month", "quarter on quarter" (or "over"). The second range is moved back 1 or 3 months.
3. ``ambiguous``: a period followed by "and last year" with no vs-word. It can mean the same
   period last year or the whole of last year, so the caller must ask; nothing is guessed.
4. ``separate``: two time phrases joined by "and" (or a vs-word) that each resolve alone, at
   least one of them not a bare year ("this quarter and 2012"), and they do not overlap
   ("this quarter and this year" is not two periods). The later period comes first,
   so the second is always the earlier one. No change is computed: the two periods may differ
   in length. "2012 and 2013" stays one range of whole years.

**A time grouping** (``time_grain``): "by|per|each|every year|quarter|month|week|day", or
"yearly|annual|quarterly|monthly|weekly|daily" (not after "average") → one row per calendar
period, with a fixed SQLite expression over the metric's time column
(``GRAIN_SQL``); the SQL is checked to contain it. It is not a date range: "sales by month in
2013" is the range 2013 AND the grain month.

Moving a range back: the same day of the month, clamped to the month's end (29 Feb → 28 Feb);
an end date on the last day of its month stays on the last day ("February" → "January" ends
on the 31st). With no period named ("sales vs last year"), the first period is the anchor's
year to date (``year_earlier``) or the anchor's month or quarter to date (``previous_period``).
"""

from __future__ import annotations

import calendar
import re
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from typing import Any, Literal

NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
             "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fourteen": 14,
             "thirty": 30, "ninety": 90}
MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS |= {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
MONTHS["sept"] = 9

_N = r"(\d{1,3}|" + "|".join(NUM_WORDS) + r")"
ROLLING_RE = re.compile(
    rf"\b(?:last|past|previous|trailing)\s+{_N}\s+(day|week|month|quarter|year)s?\b")
CURRENT_RE = re.compile(r"\b(last|latest|this|current|previous|prior)\s+(week|month|quarter|year)\b")
DAY_RE = re.compile(r"\b(today|yesterday)\b")
QUARTER_RE = re.compile(r"\bq([1-4])\s*(?:of\s+)?(20\d\d)\b|\b(20\d\d)\s*q([1-4])\b")
MONTH_RE = re.compile(r"\b(" + "|".join(sorted(MONTHS, key=len, reverse=True))
                      + r")\.?\s+(?:of\s+)?(20\d\d)\b")
YEAR_RE = re.compile(r"\b(20\d\d)\b")


# --- spelling of time words -----------------------------------------------------------------
# "this quater" must not be read as a name to look up. A word is corrected only when all of
# these hold: it is not a known time word; it is ONE edit (one letter added, dropped, changed,
# or two neighbours swapped) from exactly one time word with the same first letter; and the
# word beside it says a time word is expected ("this", "last", "next", a number before a unit;
# a year after a month name). So "sales for Mary" is never read as "May". The caller shows
# every correction.
_UNITS = ("day", "week", "month", "quarter", "year")
_UNIT_WORDS = {u + s for u in _UNITS for s in ("", "s")} | {"today", "yesterday"}
_LEADS = {"this", "last", "latest", "current", "previous", "prior", "next", "same", "past",
          "trailing", "each", "every", "per", "by"} | set(NUM_WORDS)
_FULL_MONTHS = {m.lower() for m in calendar.month_name if m}
_WORD_RE = re.compile(r"[A-Za-z]+|\d+")


def _one_edit(a: str, b: str) -> bool:
    """True if ``a`` becomes ``b`` by one insert, delete, change, or swap of neighbours."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1
                                  and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    short, long = (a, b) if len(a) < len(b) else (b, a)
    return any(long[:i] + long[i + 1:] == short for i in range(len(long)))


def _closest(word: str, targets: set[str]) -> str | None:
    """The one target a single edit away with the same first letter; None if none or several."""
    found = [t for t in targets if t[0] == word[0] and _one_edit(word, t)]
    return found[0] if len(found) == 1 else None


def fix_spelling(question: str) -> tuple[str, list[tuple[str, str]]]:
    """``question`` with misspelt time words corrected, and the (wrong, right) pairs.

    >>> fix_spelling("profit this quater and last yaer")
    ('profit this quarter and last year', [('quater', 'quarter'), ('yaer', 'year')])
    """
    words = list(_WORD_RE.finditer(question))
    known = _UNIT_WORDS | _LEADS | set(MONTHS)
    out, pos, fixes = [], 0, []
    for i, m in enumerate(words):
        w = m.group(0).lower()
        if not w.isalpha() or len(w) < 3 or w in known:
            continue
        before = words[i - 1].group(0).lower() if i else ""
        after = words[i + 1].group(0) if i + 1 < len(words) else ""
        right = None
        if before in _LEADS or before.isdigit():
            right = _closest(w, _UNIT_WORDS)
        if right is None and YEAR_RE.fullmatch(after):
            right = _closest(w, _FULL_MONTHS)
        if right is None:
            continue
        out.append(question[pos:m.start()] + right)
        pos = m.end()
        fixes.append((m.group(0), right))
    return "".join(out) + question[pos:], fixes


@dataclass
class TimeRange:
    """One period as two dates (both included), and the words and the rule it came from."""
    start: str
    end: str
    phrase: str                 # the words of the question it came from
    rule: str                   # which documented rule produced it
    column: str | None = None   # the metric's time column, set by the caller

    def to_dict(self) -> dict[str, Any]:
        """The range as plain data."""
        return asdict(self)

    @property
    def label(self) -> str:
        """The range in words; a single day is written once."""
        return self.start if self.start == self.end else f"{self.start} to {self.end}"


def _n(tok: str) -> int:
    return int(tok) if tok.isdigit() else NUM_WORDS[tok]


def _month_start(d: date, back: int = 0) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 - back, 12)
    return date(y, m + 1, 1)


def _month_end(d: date) -> date:
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def _quarter_start(d: date) -> date:
    return date(d.year, 3 * ((d.month - 1) // 3) + 1, 1)


def _range(start: date, end: date, phrase: str, rule: str) -> TimeRange:
    return TimeRange(start.isoformat(), end.isoformat(), phrase, rule)


def _rolling_start(anchor: date, n: int, unit: str) -> date:
    """The first day of the last ``n`` days, weeks, months, quarters or years up to the anchor."""
    if unit == "day":
        return anchor - timedelta(days=n - 1)
    if unit == "week":
        return anchor - timedelta(days=7 * n - 1)
    if unit == "month":
        return _month_start(anchor, n - 1)
    if unit == "quarter":
        return _month_start(_quarter_start(anchor), 3 * (n - 1))
    return date(anchor.year - n + 1, 1, 1)


def _rolling_range(m: re.Match[str], anchor: date) -> TimeRange | None:
    """"last 10 days": the N units ending on the anchor; None for N = 0."""
    n, unit = _n(m.group(1)), m.group(2)
    if n < 1:
        return None
    return _range(_rolling_start(anchor, n, unit), anchor, m.group(0),
                  f"rolling {n} {unit}(s) ending on the anchor")


def _previous_period_range(unit: str, anchor: date, phrase: str) -> TimeRange:
    """"previous month": the full calendar period before the anchor's (7 days for a week)."""
    if unit == "week":
        end = anchor - timedelta(days=7)
        return _range(end - timedelta(days=6), end, phrase, "the 7 days before the last 7")
    if unit == "month":
        s = _month_start(anchor, 1)
        return _range(s, _month_end(s), phrase, "the calendar month before the anchor's")
    if unit == "quarter":
        s = _month_start(_quarter_start(anchor), 3)
        return _range(s, _month_end(_month_start(s, -2)), phrase,
                      "the calendar quarter before the anchor's")
    return _range(date(anchor.year - 1, 1, 1), date(anchor.year - 1, 12, 31), phrase,
                  "the calendar year before the anchor's")


def _current_period_range(unit: str, anchor: date, phrase: str) -> TimeRange:
    """"this month": the anchor's calendar period up to the anchor (7 days for a week)."""
    if unit == "week":
        return _range(anchor - timedelta(days=6), anchor, phrase, "the 7 days ending on the anchor")
    if unit == "month":
        return _range(_month_start(anchor), anchor, phrase,
                      "the anchor's calendar month, up to the anchor")
    if unit == "quarter":
        return _range(_quarter_start(anchor), anchor, phrase,
                      "the anchor's calendar quarter, up to the anchor")
    return _range(date(anchor.year, 1, 1), anchor, phrase,
                  "the anchor's calendar year, up to the anchor")


def _calendar_range(m: re.Match[str], anchor: date) -> TimeRange:
    """"last|this|previous month" and the like: the current or the previous calendar period."""
    which, unit = m.groups()
    if which in ("previous", "prior"):
        return _previous_period_range(unit, anchor, m.group(0))
    return _current_period_range(unit, anchor, m.group(0))


def _day_range(m: re.Match[str], anchor: date) -> TimeRange:
    """"today" is the anchor day; "yesterday" the day before."""
    if m.group(1) == "today":
        return _range(anchor, anchor, m.group(0), "the anchor day")
    day = anchor - timedelta(days=1)
    return _range(day, day, m.group(0), "the day before the anchor")


def _named_range(q: str) -> TimeRange | None:
    """A named quarter, a named month, or whole years, in that order; None if none is named."""
    if m := QUARTER_RE.search(q):
        qn, y = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        s = date(int(y), 3 * (int(qn) - 1) + 1, 1)
        return _range(s, _month_end(_month_start(s, -2)), m.group(0), "a calendar quarter")
    if m := MONTH_RE.search(q):
        s = date(int(m.group(2)), MONTHS[m.group(1)], 1)
        return _range(s, _month_end(s), m.group(0), "a calendar month")
    years = sorted({int(y) for y in YEAR_RE.findall(q)})
    if years:
        phrase = " and ".join(str(y) for y in years)
        return _range(date(years[0], 1, 1), date(years[-1], 12, 31), phrase,
                      "whole calendar year(s)")
    return None


def resolve(question: str, anchor: date) -> TimeRange | None:
    """The first rule that matches ``question`` (lower-cased), or None."""
    q = question.lower()
    if m := ROLLING_RE.search(q):
        return _rolling_range(m, anchor)
    if m := CURRENT_RE.search(q):
        return _calendar_range(m, anchor)
    if m := DAY_RE.search(q):
        return _day_range(m, anchor)
    return _named_range(q)


# --- a time grouping: "by year", "per month" ------------------------------------------------
# "Sales by category by year" asks for one row per category AND year. Left to the SQL writer,
# the "by year" was dropped (dev, 9 Dec 2026): a year is a time word, so linking counted it
# as understood, but nothing told the writer to group by it. The grouping is now decided here,
# in code, and the SQL is checked to contain the expression (sql_writer.missing_requirements).
# Two forms count: "by|per|each|every [calendar] year|quarter|month|week|day", and the
# adjective: "monthly sales", "yearly orders", "annual profit". The adjective does not count
# after "average|avg|mean|typical" ("average monthly sales" is one number, not a list) or
# before "change|growth|average" (a governed month-on-month metric names its own period).
GRAIN_RE = re.compile(
    r"\b(?:by|per|each|every|for\s+each)\s+(?:calendar\s+)?(year|quarter|month|week|day)s?\b"
    r"|(?<!average\s)(?<!avg\s)(?<!mean\s)(?<!typical\s)"
    r"\b(yearly|annual|quarterly|monthly|weekly|daily)\b(?!\s+(?:change|growth|average))")
_ADJECTIVE = {"yearly": "year", "annual": "year", "quarterly": "quarter", "monthly": "month",
              "weekly": "week", "daily": "day"}
# The SQLite expression per grain; ``{col}`` is the metric's time column ('YYYY-MM-DD' text).
# Each one gives text that sorts in time order: "2013", "2013-Q3", "2013-07", "2013-W27".
GRAIN_SQL = {
    "year": "substr({col}, 1, 4)",
    "quarter": "substr({col}, 1, 4) || '-Q' || ((CAST(substr({col}, 6, 2) AS INTEGER) + 2) / 3)",
    "month": "substr({col}, 1, 7)",
    "week": "strftime('%Y-W%W', {col})",
    "day": "substr({col}, 1, 10)",
}


@dataclass
class TimeGrain:
    """One row per calendar period: "by year" → ``substr(<time column>, 1, 4) AS year``."""
    unit: Literal["year", "quarter", "month", "week", "day"]
    phrase: str                 # the words of the question it came from

    def expression(self, column: str) -> str:
        """The SQL that turns the time column into this period."""
        return GRAIN_SQL[self.unit].format(col=column)

    def to_dict(self, column: str) -> dict[str, Any]:
        """The grouping as plain data, for the link and the SQL writer."""
        return {"unit": self.unit, "phrase": self.phrase, "column": column,
                "expression": self.expression(column), "alias": self.unit}


def time_grain(question: str) -> TimeGrain | None:
    """The calendar period to group by, or None. No model."""
    m = GRAIN_RE.search(" ".join(question.lower().split()))
    if not m:
        return None
    return TimeGrain(m.group(1) or _ADJECTIVE[m.group(2)], m.group(0))  # type: ignore[arg-type]


# --- two periods in one question ------------------------------------------------------------

Relation = Literal["year_earlier", "previous_period", "separate", "ambiguous"]
_VS = r"(?:vs\.?|versus|compared\s+(?:with|to)|against)"
_SAME = r"same\s+(?:period|month|quarter|week|days?|year)\s+(?:of\s+|in\s+)?"
YEAR_EARLIER_RE = re.compile(
    rf"\b{_VS}\s+(?:the\s+)?(?:{_SAME})?last\s+year\b"
    rf"|\band\s+(?:the\s+)?{_SAME}last\s+year\b"
    rf"|\b(?:(?:{_VS}|and)\s+)?(?:a|one)\s+year\s+(?:ago|earlier|before)\b"
    r"|\byear[\s-](?:on|over)[\s-]year\b|\byoy\b")
PREVIOUS_RE = re.compile(
    rf"\b{_VS}\s+(?:the\s+)?(?:previous|prior|last)\s+(month|quarter)\b"
    r"|\b(month|quarter)[\s-](?:on|over)[\s-](?:month|quarter)\b")
AND_LAST_YEAR_RE = re.compile(r"\band\s+(?:the\s+)?last\s+year\b")
_JOIN_RE = re.compile(rf"\s+(?:and|{_VS})\s+")
_BARE_YEAR = "whole calendar year(s)"


@dataclass
class TwoRanges:
    """Two periods asked about in one question, and how they relate."""
    primary: TimeRange
    second: TimeRange
    relation: Relation
    rule: str                              # the documented rule, in words
    words: str                             # the question's words the rule used (understood)
    whole_year: TimeRange | None = None    # ambiguous only: the other reading

    def to_dict(self) -> dict[str, Any]:
        """Both ranges as plain data."""
        return asdict(self)


def shift_back(d: date, months: int, *, keep_month_end: bool = False) -> date:
    """``d`` moved back ``months`` months, the day clamped to the month's end."""
    y, m = divmod(d.year * 12 + d.month - 1 - months, 12)
    last = calendar.monthrange(y, m + 1)[1]
    if keep_month_end and d == _month_end(d):
        return date(y, m + 1, last)
    return date(y, m + 1, min(d.day, last))


def shift_range(tr: TimeRange, months: int, phrase: str, rule: str) -> TimeRange:
    """The whole range moved back ``months`` months; a month's last day stays a last day."""
    start = shift_back(date.fromisoformat(tr.start), months)
    end = shift_back(date.fromisoformat(tr.end), months, keep_month_end=True)
    return _range(start, end, phrase, rule)


def _primary(rest: str, anchor: date, default: TimeRange) -> TimeRange:
    return resolve(rest, anchor) or default


def _to_date(anchor: date, unit: str) -> TimeRange:
    """The default first period when the question names none: the anchor's unit to date."""
    start = {"year": date(anchor.year, 1, 1), "quarter": _quarter_start(anchor),
             "month": _month_start(anchor)}[unit]
    return _range(start, anchor, "", f"no period named: the anchor's calendar {unit}, up to the anchor")


def _cut(q: str, m: re.Match) -> str:
    return (q[:m.start()] + " " + q[m.end():]).strip()


def _year_earlier(q: str, anchor: date) -> TwoRanges | None:
    if not (m := YEAR_EARLIER_RE.search(q)):
        return None
    first = _primary(_cut(q, m), anchor, _to_date(anchor, "year"))
    second = shift_range(first, 12, "the same dates a year earlier", "moved back 12 months")
    return TwoRanges(first, second, "year_earlier",
                     f"compared with the same dates one year earlier ({second.label})",
                     f"{first.phrase} {m.group(0)}".strip())


def _previous(q: str, anchor: date) -> TwoRanges | None:
    if not (m := PREVIOUS_RE.search(q)):
        return None
    unit = m.group(1) or m.group(2)
    n = 1 if unit == "month" else 3
    first = _primary(_cut(q, m), anchor, _to_date(anchor, unit))
    second = shift_range(first, n, f"the same dates one {unit} earlier", f"moved back {n} month(s)")
    return TwoRanges(first, second, "previous_period",
                     f"compared with the same dates one {unit} earlier ({second.label})",
                     f"{first.phrase} {m.group(0)}".strip())


def _ambiguous(q: str, anchor: date) -> TwoRanges | None:
    if not (m := AND_LAST_YEAR_RE.search(q)) or not (first := resolve(_cut(q, m), anchor)):
        return None
    same = shift_range(first, 12, "the same dates a year earlier", "moved back 12 months")
    y = anchor.year - 1
    whole = _range(date(y, 1, 1), date(y, 12, 31), str(y), "a whole calendar year")
    if (same.start, same.end) == (whole.start, whole.end):       # "2013 and last year"
        return TwoRanges(first, same, "year_earlier", f"compared with the same dates one year "
                         f"earlier ({same.label})", f"{first.phrase} {m.group(0)}")
    return TwoRanges(first, same, "ambiguous",
                     f"'and last year' can mean the same dates in {y} ({same.label}) "
                     f"or the whole of {y}", f"{first.phrase} {m.group(0)}", whole_year=whole)


def _separate(q: str, anchor: date) -> TwoRanges | None:
    for m in _JOIN_RE.finditer(q):
        a, b = resolve(q[:m.start()], anchor), resolve(q[m.end():], anchor)
        if not a or not b or a.rule == b.rule == _BARE_YEAR:    # "2012 and 2013": one range
            continue
        if a.start <= b.end and b.start <= a.end:   # overlapping periods are not "separate"
            continue
        words = f"{a.phrase} {m.group(0).strip()} {b.phrase}"
        if b.start > a.start:                  # the later period first: "_earlier" stays true
            a, b = b, a
        year_back = shift_range(a, 12, b.phrase, b.rule)
        if (b.start, b.end) == (year_back.start, year_back.end):   # "Q3 2013 vs Q3 2012"
            return TwoRanges(a, b, "year_earlier", f"compared with the same dates one year "
                             f"earlier ({b.label})", words)
        return TwoRanges(a, b, "separate", f"two separate periods, {a.label} and {b.label}; "
                         "no change is computed because the periods may differ in length", words)
    return None


def resolve_two(question: str, anchor: date) -> TwoRanges | None:
    """Two periods in one question (rules in the module docstring), or None. No model."""
    q = " ".join(question.lower().split())
    for rule in (_year_earlier, _previous, _ambiguous, _separate):
        if found := rule(q, anchor):
            return found
    return None
