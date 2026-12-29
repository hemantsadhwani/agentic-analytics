"""Two periods compared: the same SQL for the earlier period, then code subtracts."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from agentic_reporting.agents.sales_chat.chat.answer import ChatAnswer
from agentic_reporting.agents.sales_chat.chat.code_sentences import compare_sentence
from agentic_reporting.agents.sales_chat.chat.model_sentence import Periods, answer_from_rows
from agentic_reporting.agents.sales_chat.chat.request import Asked
from agentic_reporting.agents.sales_chat.compare import (
    LIMIT_RE,
    CannotCompare,
    ComparedMetric,
    Table,
    combine,
    strip_limit,
    swap_dates,
)
from agentic_reporting.agents.sales_chat.sql_writer import SQLRefused, WrittenSQL, execute
from agentic_reporting.agents.sales_chat.timeframe import TwoRanges
from agentic_reporting.core import progress
from agentic_reporting.data.query import QueryResult, table_result


@dataclass(frozen=True)
class SqlRun:
    """One run of the first period's SQL: the database, the SQL as written, and its result."""
    db: str | Path
    written: WrittenSQL
    result: QueryResult


def compare_periods(ans: ChatAnswer, asked: Asked, two: TwoRanges, run: SqlRun,
                    provider: Any) -> ChatAnswer:
    """The second period: same SQL, dates swapped in code, same guarded execution; then align
    by label and subtract in Python. Refuses rather than show a misleading table."""
    lr, written, result = asked.link, run.written, run.result
    name, mdef = lr.metrics[0], lr.metric_definitions[lr.metrics[0]]
    p, s = two.primary, two.second
    try:
        sql2 = strip_limit(swap_dates(written.sql, (p.start, p.end), (s.start, s.end)))
        with progress.stage("run_sql_earlier"):
            second = execute(run.db, replace(written, sql=sql2), lr)
        # Every label of the earlier period is kept, unless the question asked for a top few
        # (then the first period's rows are the question): ADR-0034, defect d.
        cols, rows = combine(Table(result.columns, result.rows), Table(second.columns, second.rows),
                             ComparedMetric(name, two.relation, mdef.get("unit")),
                             earlier_only=not LIMIT_RE.search(written.sql))
    except (CannotCompare, SQLRefused, sqlite3.DatabaseError) as e:
        ans.status, ans.text, ans.columns, ans.rows = "refused", f"Refused: {e}", [], []
        return ans
    combined = table_result(cols, rows)
    ans.columns, ans.rows = combined.columns, combined.rows
    ans.truncated = result.truncated or second.truncated
    ans.compare = {"relation": two.relation, "rule": two.rule, "second_range": s.to_dict(),
                   "second_sql": sql2}
    if second.truncated:
        ans.assumptions.append(f"the second period has more than {len(second.rows)} rows; "
                               "a label not among them shows no earlier value")
    gone = sum(1 for r in rows[len(result.rows):])
    if gone:
        ans.assumptions.append(f"{gone} row{'s' if gone != 1 else ''} had a value only in the "
                               f"earlier period ({s.label}); shown with no value for {p.label}")
    if len(rows) == 1:
        with progress.stage("write_answer"):
            ans.text = compare_sentence(lr, cols, rows[0], (p, s))
            ans.answer_mode = "template"
        return ans
    answer_from_rows(ans, asked, combined, provider, Periods(p, s))
    return ans
