"""Two periods, one query: the pure parts of a comparison. No database, no model.

The model writes ONE query for the first period. Code makes the second query from it and
does the subtraction (ADR-0015):

    sql2 = strip_limit(swap_dates(sql, ("2013-10-01", "2013-11-29"), ("2012-10-01", "2012-11-29")))
    columns, rows = combine(Table(cols1, rows1), Table(cols2, rows2),
                            ComparedMetric("total_gross_margin", "year_earlier", "usd"))

* ``swap_dates`` replaces both date literals in ONE pass, so a replaced date is never seen
  again (a swap of start and end, or an end that equals the next start, cannot chain). It
  refuses SQL that holds any other date literal, or the period's year as a bare number
  (``CalendarYear = 2013``): that filter would not move, and the second query would answer
  a different question without saying so.
* ``strip_limit`` drops a trailing ``LIMIT n`` (top-level: nothing can follow it). "Top 5
  products this year vs last year" needs last year's value for THIS year's top 5, which may
  not be last year's top 5.
* ``combine`` aligns the second result to the first by the label columns (the columns with
  no numbers: product, territory). Rows are the first result's rows, in its order. A label
  column that holds only period labels (``2013-11``, ``Q4 2013``) is left out: the period is
  exactly what differs between the two queries, so it can never match (``period_labels``).
  With ``earlier_only`` a label that only the second result has (a product sold last year and
  not this year) is kept as a row with no first value: left out, the rows no longer add up to
  the earlier total and the fall is hidden (ADR-0034, defect d). A top-N question leaves it
  off: its second query has every label, and only the first query's N are asked for.
* ``change`` is the arithmetic: the change and the change in percent (one decimal), or, for
  a metric that is itself a percent, the change in percentage points.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from agentic_reporting.data.query import is_number

DATE_LITERAL_RE = re.compile(r"'\d{4}-\d{2}(?:-\d{2})?'")
STRING_RE = re.compile(r"'(?:[^']|'')*'")           # any quoted text, so a name is never read as a year
YEAR_NUMBER_RE = re.compile(r"(?<![\w.])((?:19|20)\d\d)(?![\w.])")
# The period labels a query can give its rows: a year, a month, a day, a quarter. The shapes
# come from SQLite strftime ('%Y', '%Y-%m', '%Y-%m-%d'), the dates in the data ('YYYY-MM-DD'),
# the forecast periods ('YYYY-MM') and the quarter labels in the skills' SQL ('Q3 2013').
PERIOD_LABEL_RE = re.compile(
    r"(?:19|20)\d\d"                                            # 2013
    r"(?:-(?:0[1-9]|1[0-2])(?:-(?:0[1-9]|[12]\d|3[01]))?"       # 2013-11, 2013-11-29
    r"|-Q[1-4])?"                                               # 2013-Q4
    r"|Q[1-4] (?:19|20)\d\d")                                   # Q4 2013
LIMIT_RE = re.compile(r"\s+LIMIT\s+\d+(?:\s+OFFSET\s+\d+)?\s*$", re.IGNORECASE)
CHANGES = ("year_earlier", "previous_period")    # relations where a change makes sense


class CannotCompare(ValueError):
    """The comparison would mislead; the caller refuses with this message."""


def swap_dates(sql: str, old: tuple[str, str], new: tuple[str, str]) -> str:
    """``sql`` with the literals ``'old[0]'``/``'old[1]'`` replaced by ``new``, in one pass."""
    mapping = {f"'{o}'": f"'{n}'" for o, n in zip(old, new, strict=True)}
    if old[0] == old[1] and new[0] != new[1]:
        raise CannotCompare("a one-day range cannot become a longer one by swapping literals")
    others = sorted(set(DATE_LITERAL_RE.findall(sql)) - set(mapping))
    if others:
        raise CannotCompare(f"the SQL holds other dates ({', '.join(others)}) that would not move")
    years = sorted({o[:4] for o in old} & set(YEAR_NUMBER_RE.findall(STRING_RE.sub("''", sql))))
    if years:
        raise CannotCompare(f"the SQL filters on the year as a number ({', '.join(years)}), "
                            "which would not move")
    return DATE_LITERAL_RE.sub(lambda m: mapping[m.group(0)], sql)


def strip_limit(sql: str) -> str:
    """``sql`` without a trailing ``LIMIT n [OFFSET m]``."""
    return LIMIT_RE.sub("", sql)


def label_columns(columns: list[str], rows: list[list[Any]]) -> list[int]:
    """Indexes of the columns that hold no number in any row (the row labels)."""
    return [i for i in range(len(columns)) if not any(is_number(r[i]) for r in rows)]


def period_labels(labels: list[int], rows1: list[list[Any]], rows2: list[list[Any]]) -> list[int]:
    """The label columns that hold only period labels, in both results: every non-empty value
    is text in one of the ``PERIOD_LABEL_RE`` shapes, and there is at least one. A column where
    only some values look like a period (a product called "2013") stays a label."""
    def is_period(i: int) -> bool:
        values = [r[i] for r in (*rows1, *rows2) if r[i] is not None]
        return bool(values) and all(isinstance(v, str) and PERIOD_LABEL_RE.fullmatch(v.strip())
                                    for v in values)
    return [i for i in labels if is_period(i)]


def value_column(columns: list[str], rows: list[list[Any]], metric: str) -> int:
    """Index of the metric's value: the column named after the metric (the SQL writer is told
    to alias it so), else the last column that is not a label."""
    if metric in columns:
        return columns.index(metric)
    labels = label_columns(columns, rows)
    return max((i for i in range(len(columns)) if i not in labels), default=len(columns) - 1)


def change(now: Any, before: Any, unit: str | None) -> dict[str, float | None]:
    """``change`` and ``change_pct`` (one decimal; None if ``before`` is 0 or missing), or
    ``change_pts`` for a metric that is itself a percent."""
    ok = is_number(now) and is_number(before)
    if unit == "pct":
        return {"change_pts": round(now - before, 1) if ok else None}
    diff = round(now - before, 2) if ok else None
    pct = round(100.0 * (now - before) / abs(before), 1) if ok and before != 0 else None
    return {"change": diff, "change_pct": pct}


@dataclass(frozen=True)
class Table:
    """One query result: its column names and its rows."""
    columns: list[str]
    rows: list[list[Any]]


@dataclass(frozen=True)
class ComparedMetric:
    """What two results compare: the metric's column, the relation between the two periods
    (``year_earlier``, ``previous_period``, ``separate``) and the metric's unit."""
    metric: str
    relation: str
    unit: str | None


def combine(first: Table, second: Table, compared: ComparedMetric, earlier_only: bool = False,
            ) -> tuple[list[str], list[list[Any]]]:
    """One table: labels, ``metric``, ``metric_earlier`` [, change columns]. ``earlier_only``:
    also a row for each label only the second result has (first value and changes None)."""
    cols1, rows1, cols2, rows2 = first.columns, first.rows, second.columns, second.rows
    metric, relation, unit = compared.metric, compared.relation, compared.unit
    labels = [i for i in label_columns(cols1, rows1) if cols1[i] != metric]
    periods = period_labels(labels, rows1, rows2)
    labels = [i for i in labels if i not in periods]       # the two periods are named in the answer
    v1, v2 = value_column(cols1, rows1, metric), value_column(cols2, rows2, metric)
    keys1, keys2 = ([tuple(r[i] for i in labels) for r in rows] for rows in (rows1, rows2))
    earlier = dict(zip(keys2, (r[v2] for r in rows2), strict=True))
    repeated = len(set(keys1)) < len(keys1) or len(set(keys2)) < len(keys2)
    if (periods and repeated) or (len(rows1) > 1 and (not labels or not set(earlier) & set(keys1))):
        raise CannotCompare("I can compare a total, or a breakdown by product or place, across "
                            "two periods, not a month-by-month list")
    extra = (["change_pts"] if unit == "pct" else ["change", "change_pct"]) \
        if relation in CHANGES else []
    columns = [cols1[i] for i in labels] + [metric, f"{metric}_earlier", *extra]
    rows = []
    for r in rows1:
        key = tuple(r[i] for i in labels)
        before = earlier.get(key) if labels else (rows2[0][v2] if rows2 else None)
        diffs = list(change(r[v1], before, unit).values()) if extra else []
        rows.append([*key, r[v1], before, *diffs])
    if earlier_only and labels:
        have = set(keys1)
        rows += [[*key, None, r[v2], *([None] * len(extra))]
                 for key, r in zip(keys2, rows2, strict=True) if key not in have]
    return columns, rows


def signed(text: str) -> str:
    """A formatted number with its sign: "+1,234.5", "-3.2"."""
    return text if text.startswith("-") else f"+{text}"
