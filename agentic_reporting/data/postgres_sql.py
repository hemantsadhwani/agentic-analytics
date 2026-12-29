"""One SQL dialect for the models, two databases underneath: SQLite's SELECT as Postgres's.

    to_postgres("SELECT ROUND(SUM(SalesAmount), 2) FROM FactSales", Target("sales_v1", columns, 201))

The models, the prompts, the tuned reader and the metric formulas all write SQLite's SQL. The numbers
live in Aurora DSQL, which speaks Postgres. So code translates each query at the one place where it
runs, and no model has to learn a second dialect (ADR-0050). ``sqlglot`` reads and writes the SQL;
this module adds what it does not do:

* rounding, division, week numbers, date arithmetic and ``LIKE`` mean the same as in SQLite;
* names are case-insensitive, and an alias may be used in ``WHERE``, ``HAVING`` and ``ORDER BY``;
* grouped rows come back in the order of their groups, as SQLite gives them.

Only what is known to mean the same is let through. Every other function, and every value whose kind
(``sql_kinds``) matters and is not clear, is refused (``CannotTranslate``), never guessed.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Mapping, Sequence, Set
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.tokens import TokenType

from agentic_reporting.data.sql_kinds import REAL, TEXT, WHOLE, Kinds, is_true_or_false, type_kind
from agentic_reporting.data.warehouse import Target

# Functions that mean the same in both, or get a rule below. No other one reaches the warehouse.
_KNOWN_FUNCTIONS = (
    exp.Sum, exp.Avg, exp.Count, exp.Min, exp.Max, exp.Round, exp.Abs, exp.Coalesce, exp.Nullif, exp.Case,
    exp.If, exp.Greatest, exp.Least, exp.And, exp.Or, exp.Exists, exp.Cast, exp.Lower, exp.Upper, exp.Trim,
    exp.Length, exp.Substring, exp.StrPosition, exp.Replace, exp.Concat, exp.GroupConcat, exp.TimeToStr,
    exp.TsOrDsToTimestamp, exp.Date, exp.RowNumber, exp.Rank, exp.DenseRank, exp.PercentRank, exp.CumeDist,
    exp.Ntile, exp.Lag, exp.Lead, exp.FirstValue, exp.LastValue)
_KIND = "kind"                      # each node's kind, written on it before the translation starts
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
    _settle_names(query, target.columns)
    for select in query.find_all(exp.Select):
        _spell_out_aliases(select, _names_from_elsewhere(query, select) | target.columns.keys())
        _keep_group_order(select)
    _keep_set_order(query)
    kinds = Kinds(query, target.columns)
    for node in query.walk():
        node.meta[_KIND] = kinds.of(node)
    query = _translate_nodes(query)
    _name_the_schema(query, target.schema)
    return _at_most(query, target.row_limit).sql(dialect="postgres")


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
def _settle_names(query: exp.Query, columns: Mapping[str, str | None]) -> None:
    """Names in lower case, as the warehouse stores them, and always in quotes: a name can never be read as
    SQL. SQLite takes ``"Internet"`` for a text when nothing has that name, so it becomes one."""
    known = columns.keys() | {alias.alias.lower() for alias in query.find_all(exp.Alias, exp.TableAlias)}
    for column in list(query.find_all(exp.Column)):
        name = column.this
        in_quotes = isinstance(name, exp.Identifier) and name.quoted and not column.table
        if in_quotes and name.this.lower() not in known:
            column.replace(exp.Literal.string(name.this))
    for name in query.find_all(exp.Identifier):
        name.set("this", name.this.lower())
        name.set("quoted", True)


def _name_the_schema(query: exp.Query, schema: str) -> None:
    """Every real table gets the schema of the live version; a WITH name does not."""
    own_names = {cte.alias for cte in query.find_all(exp.CTE)}
    for table in query.find_all(exp.Table):
        if table.db:
            raise CannotTranslate(f"a table may not name its schema: {table.sql()}")
        if table.name not in own_names:
            table.set("db", exp.to_identifier(schema, quoted=True))


def _names_from_elsewhere(query: exp.Query, select: exp.Select) -> set[str]:
    """What the other SELECTs of the query call their values. Such a name may be a column here."""
    return {item.alias for other in query.find_all(exp.Select) if other is not select
            for item in other.expressions if isinstance(item, exp.Alias)}


def _spell_out_aliases(select: exp.Select, columns: Set[str]) -> None:
    """``HAVING sales > 5`` works in SQLite when ``sales`` is an alias. Postgres needs the expression.
    A column of that name wins, as in SQLite."""
    meaning = {item.alias: item.this for item in select.expressions
               if isinstance(item, exp.Alias) and item.alias not in columns}
    for part in ("where", "having", "order"):
        clause = select.args.get(part)
        if clause is None:
            continue
        inside = clause.walk(prune=lambda node: isinstance(node, exp.Query))    # not into a subquery
        for column in [node for node in inside if isinstance(node, exp.Column)]:
            alone = part == "order" and isinstance(column.parent, exp.Ordered)
            if not column.table and column.name in meaning and not alone:
                column.replace(exp.paren(meaning[column.name].copy()))


def _keep_group_order(select: exp.Select) -> None:
    """SQLite returns groups sorted by their keys; Postgres in any order. Ask for the same order."""
    if select.args.get("order") or not isinstance(select.parent, (type(None), exp.Subquery, exp.CTE)):
        return
    group = select.args.get("group")
    if group is not None and group.expressions:
        select.order_by(*map(_rising, group.expressions), copy=False)
    elif select.args.get("distinct"):
        select.order_by(*_every_place(select), copy=False)


def _keep_set_order(query: exp.Query) -> None:
    """A UNION without ALL comes back sorted in SQLite."""
    for union in query.find_all(exp.SetOperation):
        alone = isinstance(union.parent, (type(None), exp.Subquery))
        if alone and union.args.get("distinct") and not union.args.get("order"):
            union.order_by(*_every_place(union), copy=False)


def _every_place(query: exp.Query) -> list[exp.Ordered]:
    return [_rising(exp.Literal.number(place + 1)) for place in range(len(query.selects))]


def _rising(key: exp.Expression) -> exp.Ordered:
    """From small to large, and an empty value first, as SQLite sorts."""
    return exp.Ordered(this=key.copy(), nulls_first=True)


def _at_most(query: exp.Query, most: int) -> exp.Query:
    """The query's own LIMIT, but never more rows than the app would read."""
    limit = query.args.get("limit")
    wanted = limit.expression if limit is not None else None
    if isinstance(wanted, exp.Literal) and wanted.is_int and int(wanted.name) <= most:
        return query
    if wanted is not None and not isinstance(wanted.unnest(), (exp.Literal, exp.Neg)):
        raise CannotTranslate("LIMIT must be a number")
    return query.limit(most, copy=False)


# ------------------------------------------------------------------ meaning
def _translate_nodes(query: exp.Query) -> exp.Query:
    """Each node by its rule, the inner ones first: a rule finds its arguments already translated."""
    for node in reversed(list(query.walk())):
        translated = _translate_node(node)
        if translated is not node:
            translated.meta[_KIND] = _kind(node)
            node.replace(translated)
    return query


def _translate_node(node: exp.Expression) -> exp.Expression:
    rule = _RULES.get(type(node))
    if rule is not None:
        return rule(node)
    if isinstance(node, (exp.Func, exp.Glob, exp.Collate)) and not isinstance(node, _KNOWN_FUNCTIONS):
        raise CannotTranslate(f"{_name_of(node)} is not available; use strftime, date, substr or a plain "
                              "aggregate")
    return node


def _name_of(node: exp.Expression) -> str:
    return node.name.upper() if isinstance(node, exp.Anonymous) else node.key.upper()


def _kind(node: exp.Expression) -> str | None:
    return node.meta.get(_KIND)


def _round(node: exp.Round) -> exp.Expression:
    """Postgres rounds only exact numbers to a number of places. The result stays a plain number."""
    places = node.args.get("decimals")
    if isinstance(places, exp.Neg):
        places = exp.Literal.number(0)              # SQLite does not round to tens or hundreds
    elif places is not None and not (isinstance(places, exp.Literal) and places.is_int):
        raise CannotTranslate("ROUND needs a written number of places, such as ROUND(x, 2)")
    exact = exp.Round(this=exp.cast(node.this.copy(), "numeric"), decimals=places)
    return exp.cast(exact, "double precision")


def _like(node: exp.Like) -> exp.Expression:
    """SQLite's LIKE ignores upper and lower case; Postgres calls that ILIKE, and reads a backslash in the
    pattern as a sign of its own."""
    pattern = node.expression.copy()
    if isinstance(pattern, exp.Literal) and not isinstance(node.parent, exp.Escape):
        pattern = exp.Literal.string(pattern.name.replace("\\", "\\\\"))
    return exp.ILike(this=node.this.copy(), expression=pattern, negate=node.args.get("negate"))


def _count_true(node: exp.Expression) -> exp.Expression:
    """``SUM(Status = 'SEV1')`` counts the true rows in SQLite. Postgres cannot add up true and false."""
    if is_true_or_false(node.this):
        node.set("this", exp.cast(exp.paren(node.this.copy()), "int"))
    return node


def _sum(node: exp.Expression) -> exp.Expression:
    """A sum of whole numbers is one in SQLite. In Postgres it may be a decimal, which divides with a rest."""
    if isinstance(node, exp.Sum):
        _count_true(node)
    inside = node
    while isinstance(inside, (exp.Window, exp.Filter)):
        inside = inside.this
    outermost = not isinstance(node.parent, (exp.Window, exp.Filter))
    if outermost and isinstance(inside, exp.Sum) and _kind(node) == WHOLE:
        return exp.cast(node.copy(), "bigint")
    return node


def _divide(node: exp.Binary) -> exp.Expression:
    """7 / 2 is 3 when both are whole. With a kind that is not clear, the result could be either."""
    kinds = (_kind(node.this), _kind(node.expression))
    clear = kinds == (WHOLE, WHOLE) or (REAL in kinds and isinstance(node, exp.Div))
    if not clear:
        raise CannotTranslate(f"{node.sql(dialect='sqlite')[:80]}: it is not clear whether this divides "
                              "whole numbers; multiply by 1.0 or use ROUND first")
    return node


def _cast(node: exp.Cast) -> exp.Expression:
    """SQLite cuts 1.9 to 1; Postgres would round it to 2. It writes a real number as text in its own way."""
    before, after = _kind(node.this), type_kind(node)
    if after == REAL and before is not None:
        return exp.cast(node.this.copy(), "double precision")
    if after == WHOLE and before is not None:
        value = node.this.copy()
        if is_true_or_false(value):
            return exp.cast(value, "int")
        if before == REAL:
            value = exp.Anonymous(this="TRUNC", expressions=[value])
        return exp.cast(value, "bigint")
    if after == TEXT and before in (WHOLE, TEXT) and not is_true_or_false(node.this):
        return node
    raise CannotTranslate(f"{node.sql(dialect='sqlite')[:80]} is not available in this form")


def _join_text(node: exp.Expression) -> exp.Expression:
    parts = [node.this, node.expression] if isinstance(node, exp.DPipe) else [node.this, *node.expressions]
    if any(part is not None and _kind(part) not in (TEXT, WHOLE) for part in parts if part):
        raise CannotTranslate("only text and whole numbers can be joined into a text")
    return node


def _largest(node: exp.Expression) -> exp.Expression:
    """``MAX(a, b)`` is empty in SQLite when one of them is. Postgres would skip the empty one."""
    values = [node.this, *node.expressions]
    empty = exp.or_(*(exp.Is(this=value.copy(), expression=exp.null()) for value in values))
    return exp.Case(ifs=[exp.If(this=empty, true=exp.null())], default=node.copy())


def _substring(node: exp.Substring) -> exp.Expression:
    """``substr(d, -2)`` is the end of the text in SQLite."""
    start = node.args.get("start")
    if isinstance(start, exp.Neg) and node.args.get("length") is None:
        return exp.Anonymous(this="RIGHT", expressions=[node.this.copy(), start.this.copy()])
    if not (isinstance(start, exp.Literal) and start.is_int and int(start.name) > 0):
        raise CannotTranslate("substr needs a written start place, such as substr(d, 1, 4) or substr(d, -2)")
    return node


def _compare(node: exp.Expression) -> exp.Expression:
    """SQLite never finds a worked-out number equal to a text: ``SUM(x) > '5'``. Postgres reads the 5."""
    values = [node.this, *node.expressions, *(node.args.get(name) for name in ("expression", "low", "high"))]
    values = [value.unnest() for value in values if isinstance(value, exp.Expression)]
    texts = any(isinstance(value, exp.Literal) and value.is_string for value in values)
    if texts and any(_kind(value) in (WHOLE, REAL) and not isinstance(value, (exp.Column, exp.Cast))
                     for value in values):
        raise CannotTranslate("a number is compared with a text; write the number without quotes")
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


def _now(node: exp.Expression) -> exp.Expression:
    """Only inside ``date('now')``: on its own it is not a text, as in SQLite."""
    if not isinstance(node.parent, exp.AtTimeZone):
        raise CannotTranslate("use date('now') for today")
    return node


def _named_function(node: exp.Anonymous) -> exp.Expression:
    if node.name.upper() == "DATE":
        return _date(node)
    raise CannotTranslate(f"the function {node.name} is not available in this form")


_RULES: dict[type[exp.Expression], Callable[..., exp.Expression]] = {
    exp.Round: _round, exp.Like: _like, exp.Avg: _count_true, exp.Div: _divide, exp.Mod: _divide,
    exp.Cast: _cast, exp.DPipe: _join_text, exp.Concat: _join_text, exp.GroupConcat: _join_text,
    exp.Greatest: _largest, exp.Least: _largest, exp.Substring: _substring,
    exp.TimeToStr: _strftime, exp.Date: _date, exp.Anonymous: _named_function,
    exp.CurrentTimestamp: _now,
    **dict.fromkeys((exp.Sum, exp.Filter, exp.Window), _sum),
    **dict.fromkeys((exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Between, exp.In), _compare),
}
