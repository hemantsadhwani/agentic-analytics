"""The sentences code writes from the rows, with no model call."""

from __future__ import annotations

import re
from typing import Any

from agentic_reporting.agents.sales_chat.chat.words import _TOP_N_RE
from agentic_reporting.agents.sales_chat.compare import (
    signed,
)
from agentic_reporting.agents.sales_chat.timeframe import (
    TimeRange,
)
from agentic_reporting.core.check import name_spans
from agentic_reporting.data.query import QueryResult, is_number
from agentic_reporting.data.schema_graph import (
    LinkResult,
)


def _fmt(v: Any) -> str:
    from agentic_reporting.core.providers.fake import fmt
    return fmt(v) if is_number(v) else str(v)


_PCT_LABEL_RE = re.compile(r"\(%|percent|% of", re.I)


def _in_unit(label: str, v: Any) -> str:
    """A metric value in its unit: a percent metric's 9.2 is written "9.2%" (the same rule the
    page's tile uses), so the sentence and the tile never disagree."""
    text = _fmt(v)
    return f"{text}%" if is_number(v) and _PCT_LABEL_RE.search(label) else text


_BARE_NUMBER_RE = re.compile(r"(?<![\w.,\-+])(\d{4,})(\.\d+)?(?!\w|[.,]\d)")


def with_separators(text: str, years: list[int], names: list[str] | None = None) -> str:
    """The model's checked sentence with thousands separators: "102335515" → "102,335,515".
    Code writes the format, so a model that drops the commas cannot leave a raw number on the
    page. Digits only move: the value is unchanged. A year the result or range holds, and
    digits inside a name from the data ("Discount-2002"), are left as written."""
    skip = name_spans(text, names)

    def fix(m: re.Match[str]) -> str:
        whole, frac = m.group(1), m.group(2) or ""
        if any(a <= m.start() < b for a, b in skip):
            return m.group(0)
        if not frac and len(whole) == 4 and int(whole) in set(years):
            return m.group(0)
        return f"{int(whole):,}{frac}"
    return _BARE_NUMBER_RE.sub(fix, text)


def template_answer(label: str, columns: list[str], row: list[Any]) -> str:
    """One row: "Northwest: Internet sales (USD) 1,234.5." No model call."""
    names = [str(v) for v in row if isinstance(v, str)]
    nums = [(c, v) for c, v in zip(columns, row, strict=True) if is_number(v)]
    if not nums:
        return "No data matched." if not names else ", ".join(names) + "."
    first = f"{label} {_in_unit(label, nums[0][1])}"
    rest = [f"{c.replace('_', ' ')} {_fmt(v)}" for c, v in nums[1:]]
    lead = f"{', '.join(names)}: " if names else ""
    return lead + ", ".join([first, *rest]) + "."


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def series_answer(lr: LinkResult, result: QueryResult) -> str | None:
    """One metric over time in one line, from the same rows and rules as the page's tiles:
    "Total sales (USD) by month, 2013-01 to 2013-12: 49,926,384.5 in total; highest ... in
    2013-01; lowest ...; latest full month 2013-10: ..., +36.5% on 2013-09. 2013-11 and 2013-12
    are partial: the data stops on 2013-11-29." Partial periods are left out of highest, lowest
    and latest, as the tiles leave them out. None when the rows are not one series."""
    from agentic_reporting.agents.sales_chat.blocks import additive, partial_periods
    from agentic_reporting.agents.sales_chat.blocks.figures import percent_change as _change
    from agentic_reporting.agents.sales_chat.blocks.figures import total_of as _sum
    if not lr.time_grain or not lr.metrics or len(result.rows) < 2:
        return None
    cols = result.columns
    alias = lr.time_grain["alias"]
    if alias not in cols:
        return None
    t = cols.index(alias)
    rest = [i for i in range(len(cols)) if i != t]
    if len(rest) != 1 or not all(is_number(r[rest[0]]) or r[rest[0]] is None
                                 for r in result.rows):
        return None
    label = lr.metric_definitions[lr.metrics[0]]["label"]
    unit = lr.time_grain["unit"]
    points = [(str(r[t]), r[rest[0]]) for r in result.rows if is_number(r[rest[0]])]
    if len(points) < 2:
        return None
    partial = partial_periods([x for x, _ in points], lr.data_as_of)
    whole = [p for p in points if p[0] not in partial] or points
    bits = []
    if additive(cols[rest[0]], label):
        bits.append(f"{_in_unit(label, _sum([v for _, v in points]))} in total")
    hi, lo = max(whole, key=lambda p: p[1]), min(whole, key=lambda p: p[1])
    bits += [f"highest {_in_unit(label, hi[1])} in {hi[0]}",
             f"lowest {_in_unit(label, lo[1])} in {lo[0]}"]
    if len(whole) >= 2:
        (lx, lv), (px, pv) = whole[-1], whole[-2]
        ch = None if _PCT_LABEL_RE.search(label) else _change(lv, pv)
        bits.append(f"latest full {unit} {lx}: {_in_unit(label, lv)}"
                    + (f", {signed(_fmt(ch))}% on {px}" if ch is not None else ""))
    text = f"{label} by {unit}, {points[0][0]} to {points[-1][0]}: " + "; ".join(bits) + "."
    if partial:
        text += (f" {_and(partial)} {'is' if len(partial) == 1 else 'are'} partial: the data "
                 f"stops on {lr.data_as_of}.")
    return text


GROUP_ANSWER_MIN_ROWS = 4    # fewer groups: the model's sentence is short enough


def group_answer(lr: LinkResult, result: QueryResult, question: str) -> str | None:
    """One metric across many groups in one line, by code: "Mountain-200: Total sales (USD) by
    sales territory country, 6 in all: highest United States 6,329,658.97, then Canada
    1,605,019.86; lowest Germany 810,091.49; 12,303,763.89 in total." The model listed every
    group with every decimal (the bars already show them). None for a ranking question (top or
    bottom N keeps the model), a time series, or rows that are not one name and one number."""
    from agentic_reporting.agents.sales_chat.blocks import additive, human
    from agentic_reporting.agents.sales_chat.blocks.figures import total_of as _sum
    if (lr.time_grain or not lr.metrics or lr.rank or _TOP_N_RE.search(question)
            or len(result.rows) < GROUP_ANSWER_MIN_ROWS):
        return None
    cols = result.columns
    text_cols = [i for i in range(len(cols)) if all(isinstance(r[i], str) for r in result.rows)]
    num_cols = [i for i in range(len(cols)) if i not in text_cols]
    if len(text_cols) != 1 or len(num_cols) != 1:
        return None
    n, v = text_cols[0], num_cols[0]
    points = [(r[n], r[v]) for r in result.rows if is_number(r[v])]
    if len(points) < GROUP_ANSWER_MIN_ROWS:
        return None
    label = lr.metric_definitions[lr.metrics[0]]["label"]
    dim = lr.dimensions[0]["label"] if lr.dimensions else human(cols[n]).lower()
    ranked = sorted(points, key=lambda p: p[1], reverse=True)
    (hn, hv), (sn, sv), (ln, lv) = ranked[0], ranked[1], ranked[-1]
    bits = [f"highest {hn} {_in_unit(label, hv)}, then {sn} {_in_unit(label, sv)}",
            f"lowest {ln} {_in_unit(label, lv)}"]
    if additive(cols[v], label):
        bits.append(f"{_in_unit(label, _sum([x for _, x in points]))} in total")
    names = [x for f in lr.filters for x in f["values"]]
    lead = f"{', '.join(names)}: " if names else ""
    return f"{lead}{label} by {dim}, {len(points)} in all: " + "; ".join(bits) + "."


def _filter_values(filters: list[dict[str, Any]]) -> list[str]:
    """Every resolved filter value, filter by filter."""
    values = []
    for f in filters:
        values += f["values"]
    return values


def compare_sentence(lr: LinkResult, columns: list[str], row: list[Any],
                     ranges: tuple[TimeRange, TimeRange]) -> str:
    """One compared row, no model call: both values, then the change with its sign.
    "Mountain Bikes: Total gross margin (USD) 1,234.5 from ... to ...; 987.6 from ... to ...;
    change +246.9 (+25.0%)." The lead is the row's label, else the link's filter values."""
    name = lr.metrics[0]
    label = lr.metric_definitions[name]["label"]
    cell = dict(zip(columns, row, strict=True))
    names = [str(v) for v in row if isinstance(v, str)] or _filter_values(lr.filters)
    now, before = cell[name], cell[f"{name}_earlier"]
    (p, s) = ranges
    part = (f"{label} {_in_unit(label, now) if is_number(now) else 'no data'} from {p.start} "
            f"to {p.end}; " + (_in_unit(label, before) if is_number(before) else "no data")
            + f" from {s.start} to {s.end}")
    if cell.get("change_pts") is not None:
        part += f"; change {signed(_fmt(cell['change_pts']))} percentage points"
    elif cell.get("change") is not None:
        pct = cell.get("change_pct")
        part += (f"; change {signed(_fmt(cell['change']))}"
                 + (f" ({signed(_fmt(pct))}%)" if pct is not None else ""))
    return (f"{', '.join(names)}: " if names else "") + part + "."


def compare_line(name: str, label: str, columns: list[str], row: list[Any]) -> str:
    """One row of a comparison in the code-written lines: "Wheels: Total sales (USD) no data,
    earlier 609,914.3." Each value is named by its column, so a row with no value in one
    period can never show the other period's value in its place."""
    cell = dict(zip(columns, row, strict=True))
    names = [str(v) for v in row if isinstance(v, str)]

    def val(v: Any) -> str:
        return _in_unit(label, v) if is_number(v) else "no data"
    part = f"{label} {val(cell.get(name))}, earlier {val(cell.get(f'{name}_earlier'))}"
    if cell.get("change_pts") is not None:
        part += f", change {signed(_fmt(cell['change_pts']))} percentage points"
    elif cell.get("change") is not None:
        pct = cell.get("change_pct")
        part += (f", change {signed(_fmt(cell['change']))}"
                 + (f" ({signed(_fmt(pct))}%)" if pct is not None else ""))
    return (f"{', '.join(names)}: " if names else "") + part + "."
