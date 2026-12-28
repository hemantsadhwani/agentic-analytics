"""One SQL dialect for the models, two databases underneath: SQLite's SELECT as Postgres's.

    to_postgres("SELECT ROUND(SUM(SalesAmount), 2) FROM FactSales", Target("sales_v1", columns, 201))

The models, the prompts, the tuned reader and the metric formulas all write SQLite's SQL. The numbers
live in Aurora DSQL, which speaks Postgres. So code translates each query at the one place where it
runs, and no model has to learn a second dialect (ADR-0050). ``sqlglot`` reads and writes the SQL;
this module adds what it does not do:

* rounding, week numbers, date arithmetic and ``LIKE`` mean the same as in SQLite;
* names are case-insensitive, and an alias may be used in ``WHERE``, ``HAVING`` and ``ORDER BY``;
* grouped rows come back in the order of their groups, as SQLite gives them.

What cannot be translated with the same meaning is refused (``CannotTranslate``), never guessed.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Sequence
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.tokens import TokenType

from agentic_reporting.warehouse import Target

# Functions of SQLite that Postgres lacks or reads in another way, and that no rule below handles.
_NOT_TRANSLATED = {"JULIANDAY", "UNIXEPOCH", "DATETIME", "TIME", "PRINTF", "FORMAT", "TOTAL", "TYPEOF",
                   "GLOB", "HEX", "CHANGES", "RANDOM", "TIMEDIFF"}
_MODIFIER = re.compile(r"^([+-]?\d+)\s+(day|month|year)s?$", re.IGNORECASE)
_START_OF = re.compile(r"^start of (month|year)$", re.IGNORECASE)
# %W counts weeks from the year's first Monday; the days before it are week 00.
_WEEK = ("LPAD(((EXTRACT(DOY FROM {day})::int + 7 - EXTRACT(ISODOW FROM {day})::int) / 7)::text, 2, '0')")
_DATE_CODES = {"%Y": "YYYY", "%m": "MM", "%d": "DD", "%j": "DDD"}


class CannotTranslate(sqlite3.DatabaseError):
    """No Postgres query with the same meaning. A database error, so the SQL writer gets its repair turn."""


def to_postgres(sql: str, target: Target, values: Sequence[Any] = ()) -> str:
    """The same SELECT in Postgres's words, reading the tables of ``target.schema``."""
    try:
        query = sqlglot.parse_one(_number_the_marks(sql, values), read="sqlite")
    except sqlglot.errors.SqlglotError as error:
        raise CannotTranslate(f"the SQL could not be read: {str(error)[:200]}") from error
    if not isinstance(query, exp.Query):
        raise CannotTranslate("only a SELECT can be translated")
    _fill_in(query, values)
    _lower_names(query)
    for select in query.find_all(exp.Select):
        _spell_out_aliases(select, target.columns)
        _keep_group_order(select)
    query = _translate_nodes(query)
    _name_the_schema(query, target.schema)
    if query.args.get("limit") is None:
        query = query.limit(target.row_limit, copy=False)
    return query.sql(dialect="postgres")


def _number_the_marks(sql: str, values: Sequence[Any]) -> str:
    """Each ``?`` outside a text gets its place in the row of values: ``:v0``, ``:v1``."""
    tokens = sqlglot.tokenize(sql, read="sqlite")
    marks = [token for token in tokens if token.token_type is TokenType.PLACEHOLDER]
    if len(marks) != len(values):
        raise CannotTranslate(f"the query has {len(marks)} marks for {len(values)} values")
    for place in reversed(range(len(marks))):
        mark = marks[place]
        sql = f"{sql[:mark.start]}:v{place}{sql[mark.end + 1:]}"
    return sql


def _fill_in(query: exp.Query, values: Sequence[Any]) -> None:
    """Each mark becomes its value, written as a literal by sqlglot, which quotes it safely."""
    for mark in list(query.find_all(exp.Placeholder)):
        mark.replace(exp.convert(values[int(mark.name.removeprefix("v"))]))


# ------------------------------------------------------------------ names
def _lower_names(query: exp.Query) -> None:
    """Postgres stores unquoted names in lower case; SQLite does not care."""
    for name in query.find_all(exp.Identifier):
        name.set("this", name.this.lower())
        name.set("quoted", False)


def _name_the_schema(query: exp.Query, schema: str) -> None:
    """Every real table gets the schema of the live version; a WITH name does not."""
    own_names = {cte.alias for cte in query.find_all(exp.CTE)}
    for table in query.find_all(exp.Table):
        if table.db:
            raise CannotTranslate(f"a table may not name its schema: {table.sql()}")
        if table.name not in own_names:
            table.set("db", exp.to_identifier(schema))


def _spell_out_aliases(select: exp.Select, columns: frozenset[str]) -> None:
    """``HAVING sales > 5`` works in SQLite when ``sales`` is an alias. Postgres needs the expression."""
    meaning = {item.alias: item.this for item in select.expressions
               if isinstance(item, exp.Alias) and item.alias not in columns}
    for part in ("where", "having", "order"):
        clause = select.args.get(part)
        if clause is None:
            continue
        for column in list(clause.find_all(exp.Column)):
            alone = part == "order" and isinstance(column.parent, exp.Ordered)
            if not column.table and column.name in meaning and not alone:
                column.replace(exp.paren(meaning[column.name].copy()))


def _keep_group_order(select: exp.Select) -> None:
    """SQLite returns groups sorted by their keys; Postgres in any order. Ask for the same order."""
    if select.args.get("order") or not isinstance(select.parent, (type(None), exp.Subquery)):
        return
    group = select.args.get("group")
    if group is not None and group.expressions:
        select.order_by(*(key.copy() for key in group.expressions), copy=False)
    elif select.args.get("distinct"):
        select.order_by(*(str(place + 1) for place in range(len(select.expressions))), copy=False)


# ------------------------------------------------------------------ meaning
def _translate_nodes(query: exp.Query) -> exp.Query:
    """Each node by its rule, the inner ones first: a rule finds its arguments already translated."""
    for node in reversed(list(query.walk())):
        translated = _translate_node(node)
        if translated is not node:
            node.replace(translated)
    return query


def _translate_node(node: exp.Expression) -> exp.Expression:
    rule = _RULES.get(type(node))
    if rule is not None:
        return rule(node)
    name = node.name.upper() if isinstance(node, exp.Anonymous) else node.key.upper()
    if name in _NOT_TRANSLATED:
        raise CannotTranslate(f"the function {name} is not available; use strftime, date or substr")
    return node


def _round(node: exp.Round) -> exp.Expression:
    """Postgres rounds only exact numbers to a number of places. The result stays a plain number."""
    exact = exp.Round(this=exp.cast(node.this.copy(), "numeric"), decimals=node.args.get("decimals"))
    return exp.cast(exact, "double precision")


def _like(node: exp.Like) -> exp.Expression:
    """SQLite's LIKE ignores upper and lower case; Postgres calls that ILIKE."""
    return exp.ILike(this=node.this.copy(), expression=node.expression.copy())


def _count_true(node: exp.Expression) -> exp.Expression:
    """``SUM(Status = 'SEV1')`` counts the true rows in SQLite. Postgres cannot add up true and false."""
    if isinstance(node.this, (exp.Predicate, exp.Connector, exp.Not)):
        node.set("this", exp.cast(exp.paren(node.this.copy()), "int"))
    return node


def _strftime(node: exp.TimeToStr) -> exp.Expression:
    """``strftime('%Y-W%W', d)``: each code on its own, joined with the text between them."""
    moment = node.this.this if isinstance(node.this, exp.TsOrDsToTimestamp) else node.this
    day = f"CAST({moment.sql(dialect='postgres')} AS DATE)"
    parts = [_date_part(piece, day) for piece in re.split(r"(%.)", node.args["format"].name) if piece]
    return _postgres("(" + " || ".join(parts) + ")")


def _date_part(piece: str, day: str) -> str:
    if piece == "%W":
        return _WEEK.format(day=day)
    if piece in _DATE_CODES:
        return f"TO_CHAR({day}, '{_DATE_CODES[piece]}')"
    if piece.startswith("%"):
        raise CannotTranslate(f"strftime's {piece} is not available; use %Y, %m, %d, %j or %W")
    return exp.Literal.string(piece).sql(dialect="postgres")


def _date(node: exp.Expression) -> exp.Expression:
    """``date(value, modifier, ...)`` as 'YYYY-MM-DD' text, the way SQLite writes it."""
    arguments = node.expressions if isinstance(node, exp.Anonymous) else [node.this, *node.expressions]
    if all(isinstance(argument, exp.Literal) for argument in arguments):
        return _date_now(arguments)
    if not all(isinstance(argument, exp.Literal) for argument in arguments[1:]):
        raise CannotTranslate("a date modifier must be written out, such as '-1 month'")
    day = f"CAST({arguments[0].sql(dialect='postgres')} AS DATE)"
    for modifier in arguments[1:]:
        day = _move(day, modifier.name.strip())
    return _postgres(f"TO_CHAR({day}, 'YYYY-MM-DD')")


def _date_now(arguments: list[exp.Expression]) -> exp.Expression:
    """Nothing in it depends on a row, so SQLite itself works the date out."""
    with sqlite3.connect(":memory:") as calculator:
        marks = ", ".join("?" for _ in arguments)
        found = calculator.execute(f"SELECT date({marks})", [a.name for a in arguments]).fetchone()[0]
    if found is None:
        raise CannotTranslate("this is not a date SQLite understands")
    return exp.Literal.string(found)


def _move(day: str, modifier: str) -> str:
    """One modifier of ``date``. SQLite lets a month overflow: 31 January + 1 month is 3 March."""
    if start := _START_OF.match(modifier):
        return f"CAST(DATE_TRUNC('{start[1].lower()}', {day}) AS DATE)"
    step = _MODIFIER.match(modifier)
    if step is None:
        raise CannotTranslate(f"the date modifier {modifier!r} is not available")
    count, unit = int(step[1]), step[2].lower()
    if unit == "day":
        return f"({day} + {count})"
    first = f"CAST(DATE_TRUNC('month', {day}) + INTERVAL '{count} {unit}' AS DATE)"
    return f"({first} + CAST(EXTRACT(DAY FROM {day}) AS INT) - 1)"


def _postgres(sql: str) -> exp.Expression:
    return sqlglot.parse_one(sql, read="postgres")


def _named_function(node: exp.Anonymous) -> exp.Expression:
    if node.name.upper() == "DATE":
        return _date(node)
    if node.name.upper() in _NOT_TRANSLATED | {"STRFTIME"}:
        raise CannotTranslate(f"the function {node.name} is not available in this form")
    return node


_RULES: dict[type[exp.Expression], Callable[..., exp.Expression]] = {
    exp.Round: _round, exp.Like: _like, exp.Sum: _count_true, exp.Avg: _count_true,
    exp.TimeToStr: _strftime, exp.Date: _date, exp.Anonymous: _named_function,
}
