"""SQL from a checked reading, written by code (ADR-0032). No model writes this SQL.

A question the question reader read (``reader``) reaches here as a ``LinkResult`` whose every
part was decided or checked in code: the governed metric, the group-by columns, the resolved
value filters, the resolved dates, the time grain and the ranking. Compiling it is mechanical:

    SELECT <group-by columns>, <time grain> AS <alias>, <metric expression> AS <metric>
    FROM <the metric's table>
    JOIN <each step of the join path, many side to one side>
    WHERE <column> = '<value>' | <column> IN (...) AND <time column> BETWEEN '<start>' AND '<end>'
    GROUP BY 1, 2, ...
    ORDER BY <metric> DESC|ASC LIMIT <n>        -- only with a ranking

The expression is the governed one, copied from ``specs/metrics.yaml``: the same definition a
scheduled report uses. The result then goes through the same guards as model-written SQL
(``spec.validate_sql``, every resolved literal present, read-only execution over the linked
tables only), so the compiler is held to the same rules as a model, and a bug in it is
refused, not executed.

Two periods: the query is written for the first period; ``compare_periods`` in
``chat/two_periods.py`` swaps the dates for the second, as it does for model-written SQL.
"""

from __future__ import annotations

from pathlib import Path

from agentic_reporting.agents.sales_chat.sql_writer import (
    SQLRefused,
    WrittenSQL,
    execute,
    missing_requirements,
    sql_literal,
)
from agentic_reporting.core import progress
from agentic_reporting.data.query import QueryResult
from agentic_reporting.data.schema_graph import LinkResult
from agentic_reporting.data.spec import UnsafeSQL, validate_sql

PROVIDER = "code"
MODEL = "sql_compile"


def _q(name: str) -> str:
    """``DimProduct.EnglishProductName`` as written in SQL (plain names need no quotes)."""
    return ".".join(p if p.isidentifier() else f'"{p}"' for p in name.split(".", 1))


def group_columns(lr: LinkResult) -> list[str]:
    """The columns to group by: the governed dimensions on the link, in the order read."""
    return [d["column"] for d in lr.dimensions]


def _join_lines(lr: LinkResult) -> list[str]:
    """One JOIN per table on the link's join path, after the anchor (the first table)."""
    lines = []
    joined = {lr.tables[0]}
    for j in lr.join_path:
        if j.right_table in joined:
            continue
        lines.append(f"JOIN {_q(j.right_table)} ON {_q(j.left_table + '.' + j.left_column)} = "
                     f"{_q(j.right_table + '.' + j.right_column)}")
        joined.add(j.right_table)
    return lines


def _where_conditions(lr: LinkResult) -> list[str]:
    """Each resolved filter on its column, then the resolved dates on the time column."""
    where = []
    for f in lr.filters:
        vals = [sql_literal(v) for v in f["values"]]
        where.append(f"{_q(f['column'])} = {vals[0]}" if len(vals) == 1
                     else f"{_q(f['column'])} IN ({', '.join(vals)})")
    if lr.time_range:
        tr = lr.time_range
        where.append(f"{_q(tr['column'])} BETWEEN {sql_literal(tr['start'])} AND "
                     f"{sql_literal(tr['end'])}")
    return where


def compile_sql(lr: LinkResult) -> str:
    """One SELECT for ``lr``. Raises ``SQLRefused`` if the link has no metric or no table."""
    if not lr.metrics or not lr.tables:
        raise SQLRefused("nothing to compile: the reading has no metric or no table")
    name = lr.metrics[0]
    mdef = lr.metric_definitions[name]
    groups = group_columns(lr)
    select = [_q(c) for c in groups]
    if lr.time_grain:
        select.append(f"{lr.time_grain['expression']} AS {lr.time_grain['alias']}")
    select.append(f"{mdef['expression']} AS {name}")
    sql = [f"SELECT {', '.join(select)}", f"FROM {_q(lr.tables[0])}", *_join_lines(lr)]
    where = _where_conditions(lr)
    if where:
        sql.append("WHERE " + " AND ".join(where))
    n_groups = len(groups) + (1 if lr.time_grain else 0)
    if n_groups:
        sql.append("GROUP BY " + ", ".join(str(i) for i in range(1, n_groups + 1)))
    if lr.rank and n_groups:
        order = "DESC" if lr.rank["order"] == "top" else "ASC"
        sql.append(f"ORDER BY {n_groups + 1} {order} LIMIT {int(lr.rank['n'])}")
    elif lr.time_grain:
        sql.append(f"ORDER BY {n_groups}")
    return "\n".join(sql)


def compile_written(lr: LinkResult) -> WrittenSQL:
    """``compile_sql`` held to the model's rules: safe SQL, every resolved literal present."""
    sql = compile_sql(lr)
    missing = missing_requirements(sql, lr)
    if missing:                       # a compiler bug: refuse, never run a bigger question
        raise SQLRefused(f"compiled SQL does not apply {'; '.join(missing)}")
    try:
        sql = validate_sql(sql)
    except UnsafeSQL as e:
        raise SQLRefused(f"compiled SQL failed the guard: {e}") from e
    return WrittenSQL(sql=sql, uses_metrics=[lr.metrics[0]],
                      rationale="compiled by code from a checked reading", provider=PROVIDER,
                      model=MODEL, cost_usd=0.0)


def compile_and_execute(lr: LinkResult, db_path: str | Path) -> tuple[WrittenSQL, QueryResult]:
    """Compile, then run through the same read-only path (linked tables only)."""
    with progress.stage("write_sql"):
        written = compile_written(lr)
    with progress.stage("run_sql"):
        return written, execute(db_path, written, lr)
