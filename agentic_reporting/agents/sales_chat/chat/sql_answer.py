"""The SQL route: exact dates, the SQL written and run, then the answer from its rows."""

from __future__ import annotations

import calendar
import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from agentic_reporting.agents.sales_chat.chat.answer import ChatAnswer
from agentic_reporting.agents.sales_chat.chat.code_sentences import template_answer
from agentic_reporting.agents.sales_chat.chat.database import complete_through, completeness_notes
from agentic_reporting.agents.sales_chat.chat.model_sentence import Periods, answer_from_rows
from agentic_reporting.agents.sales_chat.chat.request import Asked, Warehouse
from agentic_reporting.agents.sales_chat.chat.two_periods import SqlRun, compare_periods
from agentic_reporting.agents.sales_chat.sql_writer import SQLRefused, WrittenSQL, write_and_execute
from agentic_reporting.agents.sales_chat.timeframe import (
    AND_LAST_YEAR_RE,
    TimeRange,
    TwoRanges,
    resolve,
    resolve_two,
    time_grain,
)
from agentic_reporting.agents.sales_chat.understood import safe_hierarchy, understood
from agentic_reporting.core import progress
from agentic_reporting.core.prompt_guard import safe_error
from agentic_reporting.core.providers.base import ProviderUnavailable
from agentic_reporting.data.query import QueryResult
from agentic_reporting.data.schema_graph import LinkResult
from agentic_reporting.data.values import filters_from


@dataclass(frozen=True)
class _Dates:
    """The dates a SQL answer uses: the anchor (the day every source of the metric's data has
    reached), each source's last day, two periods (or None), and the period asked about."""
    anchor: date | None
    last: dict[str, date]
    two: TwoRanges | None
    primary: TimeRange | None


def _resolve_dates(warehouse: Warehouse, time_column: str | None, rest: str) -> _Dates:
    """Time words to exact dates, anchored on the metric's data; nothing without a time column."""
    if not time_column:
        return _Dates(None, {}, None, None)
    anchor, last = complete_through(warehouse.db, time_column, warehouse.schema)
    if anchor is None:
        return _Dates(None, last, None, None)
    two = resolve_two(rest, anchor)
    primary = two.primary if two else resolve(rest, anchor)
    return _Dates(anchor, last, two, primary)


def _apply_dates(lr: LinkResult, mdef: dict[str, Any], dates: _Dates, rest: str) -> list[str]:
    """The resolved dates and time grouping, set on the link for the SQL writer. Returns a
    note for a grouping that is not applied."""
    tr = dates.primary
    if tr:
        tr.column = mdef["time_column"]
        lr.time_range = tr.to_dict()
    lr.compare_periods = dates.two is not None      # the writer is told: totals, no grouping by time
    lr.data_as_of = dates.anchor.isoformat() if dates.anchor else None
    # "by year": one row per calendar year, decided here; the SQL is checked to group by it.
    # Two periods are compared as one total each, so a grouping by time is not applied.
    grain = time_grain(rest) if mdef.get("time_column") else None
    if grain and dates.two:
        return [f"'{grain.phrase}' not applied: comparing two periods gives one total per period"]
    if grain:
        lr.time_grain = grain.to_dict(mdef["time_column"])
    return []


def _assumptions(lr: LinkResult, anchor: date | None, tr: TimeRange | None,
                 last: dict[str, date] | None = None, two: TwoRanges | None = None) -> list[str]:
    out = []
    if lr.metrics:
        d = lr.metric_definitions[lr.metrics[0]]
        out.append(f"{d['label']} = {d['expression']} (owner: {d['owner']}). {d['description']}")
    if tr:
        out.append(f"'{tr.phrase}' read as {tr.label} ({tr.rule})" if tr.phrase
                   else f"{tr.label} ({tr.rule})")
    if two:
        out.append(f"{two.rule} [rule: {two.relation}]")
    out += completeness_notes(last or {}, [tr, *([two.second] if two else [])] if tr else [])
    if anchor:
        out.append(f"the data ends on {anchor.isoformat()}; relative dates count back from it")
        last_day = calendar.monthrange(anchor.year, anchor.month)[1]
        in_last_month = tr is not None and tr.start >= anchor.replace(day=1).isoformat()
        if in_last_month and tr.end == anchor.isoformat() and anchor.day < last_day:
            out.append(f"{anchor.strftime('%B %Y')} is a partial month: the data stops on day "
                       f"{anchor.day}")
    for d in lr.dimensions:
        out.append(f"'{d['phrase']}' read as {d['label']} ({d['column']}), a governed dimension")
    if lr.time_grain:
        g = lr.time_grain
        out.append(f"'{g['phrase']}' read as one row per calendar {g['unit']}: "
                   f"{g['expression']} AS {g['alias']}")
    for f in lr.filters:
        vals = ", ".join(repr(v) for v in f["values"])
        out.append(f"{', '.join(repr(p) for p in f['phrases'])} read as {f['label']} "
                   f"{f['column']} = {vals}")
        for a in f["alternatives"]:
            out.append(f"  (the same words are also a {a})")
    return out


def _answer_fields(warehouse: Warehouse, asked: Asked, dates: _Dates,
                   notes: list[str]) -> dict[str, Any]:
    """The fields every SQL answer carries, refused or answered: the metric, filters, dates,
    assumptions, "Understood as" lines, tables and join path."""
    lr = asked.link
    mdef = lr.metric_definitions[lr.metrics[0]]
    hierarchy = safe_hierarchy(warehouse.db, warehouse.index)
    return dict(metric={"name": lr.metrics[0], **mdef}, filters=lr.filters,
                time_range=lr.time_range, data_as_of=lr.data_as_of,
                assumptions=_assumptions(lr, dates.anchor, dates.primary, dates.last, dates.two)
                + notes,
                understood=understood(lr, asked.matches, dates.primary, dates.two, hierarchy),
                tables=lr.tables,
                join_path=[f"{j.left_table}.{j.left_column} = {j.right_table}.{j.right_column}"
                           for j in lr.join_path])


def _write_and_run(db: str | Path, asked: Asked, sql_provider: Any,
                   compiled: bool) -> tuple[WrittenSQL, QueryResult]:
    """The SQL, written by code from a checked reading (``compiled``) or by the model, then
    run read-only. Raises ``SQLRefused`` or ``ProviderUnavailable``."""
    if compiled:
        from agentic_reporting.agents.sales_chat.sql_compile import compile_and_execute
        try:
            return compile_and_execute(asked.link, db)
        except sqlite3.DatabaseError as e:
            raise SQLRefused(f"compiled SQL failed in SQLite: {e}") from e
    return write_and_execute(asked.question, asked.link, sql_provider, db)


def _empty(result: QueryResult) -> bool:
    return not result.rows or all(all(v is None for v in r) for r in result.rows)


def answer_from_sql(warehouse: Warehouse, asked: Asked, sql_provider: Any, answer_provider: Any,
                    compiled: bool = False) -> ChatAnswer:
    """``compiled``: the link is a checked model reading; code writes the SQL
    (``sql_compile``), no model does."""
    question, lr = asked.question, asked.link
    lr.filters = filters_from(asked.matches)
    mdef = lr.metric_definitions[lr.metrics[0]]
    with progress.stage("resolve_dates"):
        dates = _resolve_dates(warehouse, mdef.get("time_column"), asked.rest)
        if dates.two and dates.two.relation == "ambiguous":
            return _ask_back(question, dates.two)
    notes = _apply_dates(lr, mdef, dates, asked.rest)
    base = _answer_fields(warehouse, asked, dates, notes)
    try:
        written, result = _write_and_run(warehouse.db, asked, sql_provider, compiled)
    except SQLRefused as e:
        return ChatAnswer("refused", question, f"Refused: {e}", **base)
    except ProviderUnavailable as e:
        return ChatAnswer("unavailable", question, f"The model is not available: {safe_error(e)}", **base)
    ans = ChatAnswer("answered", question, "", route="sql", sql=written.sql,
                     columns=result.columns,
                     rows=result.rows, truncated=result.truncated, sql_repaired=written.repaired,
                     repair_reasons=written.repair_reasons, first_sql=written.first_sql,
                     model=f"{written.provider}/{written.model}",
                     input_tokens=written.input_tokens, output_tokens=written.output_tokens,
                     cost_usd=written.cost_usd, **base)
    ans.assumptions = ans.assumptions + written.code_fixes
    tr = dates.primary
    if _empty(result):
        with progress.stage("write_answer"):
            ans.text = (f"No {mdef['label'].lower()} matched"
                        + (f" for {tr.label}" if tr else "") + ".")
            ans.answer_mode = "template"
        return ans
    if dates.two:
        return compare_periods(ans, asked, dates.two, SqlRun(warehouse.db, written, result),
                               answer_provider)
    if len(result.rows) == 1:
        with progress.stage("write_answer"):
            ans.text = template_answer(mdef["label"], result.columns, result.rows[0])
            ans.answer_mode = "template"
        return ans
    answer_from_rows(ans, asked, result, answer_provider, Periods(tr))
    return ans


def _ask_back(question: str, two: TwoRanges) -> ChatAnswer:
    """"this quarter and last year": two readings, two rephrased questions. Never a guess."""
    y = two.whole_year.phrase if two.whole_year else ""
    sub = re.compile(AND_LAST_YEAR_RE.pattern, re.I).sub
    return ChatAnswer("clarify", question, f"Do you mean the same dates last year "
                      f"({two.second.label}), or the whole of {y}?", options=[
                          {"label": f"the same dates last year ({two.second.label})",
                           "rephrase": sub("vs the same period last year", question, count=1)},
                          {"label": f"the whole of {y}",
                           "rephrase": sub(f"and {y}", question, count=1)}])
