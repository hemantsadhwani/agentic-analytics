"""The join guard: every join in the SQL must be a join the schema graph has (ADR-0034).

    problems = join_problems(sql, link_result)      # [] = every join is a known one

The other guards read the SQL's shape (one SELECT, no writes), its tables (the linked subset
only) and its literals (every resolved filter and date). None of them read the join
conditions. A model that joined two linked tables on the wrong pair of columns

    JOIN DimProductCategory ON DimProduct.ProductSubcategoryKey = DimProductCategory.ProductCategoryKey

passed all of them and returned numbers that looked right (found 15 Dec 2026, gemma-3-12b:
"Bikes sales in Europe by channel in Q3 2013 vs the previous quarter"). Schema linking already
decided the join path in code; this guard holds the SQL to it:

* every ``JOIN`` has an ``ON`` (or a ``USING``) that ties the joined table to an earlier one
  by a pair of columns on the link's join path; ``NATURAL``, ``CROSS`` and comma joins are
  refused, because nothing in them can be checked;
* every ``table.column = table.column`` between two different tables, anywhere in the SQL,
  is such a pair; a comparison other than ``=`` between two tables' columns is refused;
* a name that is not a linked table (a ``WITH`` name, a sub-select's alias) is not on the join
  path. Joining one by an expression is a filter and is left alone; joining one by
  ``name.column = table.column`` must use the two column NAMES of a known pair, so a wrong
  pair of keys cannot be hidden behind a ``WITH``. This is the guard's weak side, by design:
  what a ``WITH`` holds is read where it is written, not where it is joined.

No model, no SQL parser: the join conditions are found with patterns over the SQL with its
quoted text masked. What cannot be read is a problem, never a pass. The caller
(``sql_writer.missing_requirements``) turns a problem into one repair turn and then a refusal.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_STRING_RE = re.compile(r"'(?:[^']|'')*'")
_NAME = r'(?:"[^"]+"|\[[^\]]+\]|`[^`]+`|\w+)'
_KEYWORDS = frozenset([
    "on", "join", "inner", "left", "right", "full", "outer", "cross", "natural", "using", "where",
    "group", "order", "limit", "having", "union", "intersect", "except", "select", "from", "as",
    "and", "or", "not",
])
# FROM x [AS] a | JOIN x [AS] a   (x may be "(": a sub-select, read by its alias later)
_NOT_ALIAS = "|".join(sorted(_KEYWORDS))
_SOURCE_RE = re.compile(rf"\b(FROM|JOIN)\s+({_NAME})(?:\s+(?:AS\s+)?(?!(?:{_NOT_ALIAS})\b)({_NAME}))?",
                        re.IGNORECASE)
_SUBSELECT_ALIAS_RE = re.compile(rf"\)\s*(?:AS\s+)?({_NAME})\s+(?:ON|USING)\b", re.IGNORECASE)
_JOIN_RE = re.compile(r"\b((?:NATURAL\s+|CROSS\s+)?(?:(?:INNER|LEFT|RIGHT|FULL)\s+)?(?:OUTER\s+)?)JOIN\b",
                      re.IGNORECASE)
_END_RE = re.compile(r"\b(?:JOIN|WHERE|GROUP\s+BY|ORDER\s+BY|LIMIT|HAVING|UNION|INTERSECT|EXCEPT"
                     r"|NATURAL|CROSS|INNER|LEFT|RIGHT|FULL)\b", re.IGNORECASE)
_COL = rf"({_NAME})\s*\.\s*({_NAME})"
_PAIR_RE = re.compile(rf"{_COL}\s*(=|==|<>|!=|<=|>=|<|>)\s*{_COL}")
_USING_RE = re.compile(rf"\bUSING\s*\(\s*({_NAME}(?:\s*,\s*{_NAME})*)\s*\)", re.IGNORECASE)
_COMMA_FROM_RE = re.compile(rf"\bFROM\s+{_NAME}(?:\s+(?:AS\s+)?{_NAME})?\s*,", re.IGNORECASE)


def _bare(name: str) -> str:
    return name.strip('"`[]')


def _mask(sql: str) -> str:
    return _STRING_RE.sub(lambda m: "'" + "x" * (len(m.group(0)) - 2) + "'", sql)


def _known_pairs(link_result: Any) -> set[frozenset[tuple[str, str]]]:
    return {frozenset({(j.left_table.lower(), j.left_column.lower()),
                       (j.right_table.lower(), j.right_column.lower())})
            for j in link_result.join_path}


def _sources(masked: str) -> dict[str, str]:
    """alias (and the name itself) -> table name, lower case, for every FROM and JOIN."""
    out: dict[str, str] = {}
    for m in _SOURCE_RE.finditer(masked):
        table = _bare(m.group(2)).lower()
        if table in _KEYWORDS:
            continue
        out.setdefault(table, table)
        alias = _bare(m.group(3) or "").lower()
        if alias and alias not in _KEYWORDS:
            out[alias] = table
    for m in _SUBSELECT_ALIAS_RE.finditer(masked):          # (SELECT ...) AS x ON ...
        alias = _bare(m.group(1)).lower()
        if alias not in _KEYWORDS:
            out.setdefault(alias, alias)
    return out


def _after_subselect(masked: str, pos: int) -> int:
    """``pos`` is just after JOIN. If a sub-select follows, the index after its closing
    bracket; else ``pos``."""
    k = pos
    while k < len(masked) and masked[k].isspace():
        k += 1
    if k >= len(masked) or masked[k] != "(":
        return pos
    depth = 0
    for n in range(k, len(masked)):
        depth += {"(": 1, ")": -1}.get(masked[n], 0)
        if depth == 0:
            return n + 1
    return pos


@dataclass
class _Joins:
    """What the join guard reads once per SQL: the SQL and its masked copy, the link's join
    pairs, the linked tables, the column-name pairs, and alias -> table."""
    sql: str
    masked: str
    known: set[frozenset[tuple[str, str]]]
    linked: set[str]
    names: set[frozenset[str]]
    sources: dict[str, str]

    def side(self, alias: str, column: str) -> tuple[str, str]:
        """(table, column) of ``alias.column``, lower case; an unknown alias stays itself."""
        return self.sources.get(_bare(alias).lower(), _bare(alias).lower()), _bare(column).lower()

    def is_known(self, a: tuple[str, str], b: tuple[str, str]) -> bool:
        """True if the two sides are a join on the link's join path."""
        if frozenset({a, b}) in self.known:
            return True
        # a WITH name or a sub-select's alias: its columns keep the names of a known pair
        if a[0] not in self.linked or b[0] not in self.linked:
            return frozenset({a[1], b[1]}) in self.names
        return False


@dataclass
class _JoinClause:
    """One JOIN: where its condition starts, the condition (masked), the text shown in a
    problem, and the table (or alias) it brings in."""
    start: int
    cond: str
    shown: str
    joined: str


def _read_joins(sql: str, link_result: Any) -> _Joins:
    """The SQL with its quoted text masked, and the link's join pairs and tables."""
    masked = _mask(sql)
    known = _known_pairs(link_result)
    return _Joins(sql=sql, masked=masked, known=known,
                  linked={t.lower() for t in link_result.tables},
                  names={frozenset(c for _, c in pair) for pair in known},
                  sources=_sources(masked))


def _joined_table(joins: _Joins, join_end: int, start: int, cond: str) -> str:
    """The table (or alias) a JOIN ending at ``join_end`` brings in."""
    if start == join_end:                                 # JOIN <table> [AS] <alias>
        head = _SOURCE_RE.match(joins.masked, join_end - 4)
        alias = _bare((head.group(3) if head else "") or "").lower()
        name = _bare(head.group(2)).lower() if head else ""
        return joins.sources.get(alias if alias and alias not in _KEYWORDS else name, name)
    m = re.match(rf"\s*(?:AS\s+)?({_NAME})", cond, re.IGNORECASE)   # JOIN (SELECT ...) [AS] <alias>
    return _bare(m.group(1)).lower() if m else ""


def _join_clause(joins: _Joins, join: re.Match[str]) -> _JoinClause:
    """The condition of one JOIN: from after the table (or sub-select) to the next clause."""
    start = _after_subselect(joins.masked, join.end())
    nxt = _END_RE.search(joins.masked, start)
    end = nxt.start() if nxt else len(joins.masked)
    cond = joins.masked[start:end]
    shown = " ".join(joins.sql[join.end():end].split())[:120]
    return _JoinClause(start, cond, shown, _joined_table(joins, join.end(), start, cond))


def _is_using_pair(pair: frozenset[tuple[str, str]], joined: str, column: str) -> bool:
    """True if ``pair`` joins ``joined`` on a column called ``column`` on both sides."""
    return joined in {table for table, _ in pair} and {col for _, col in pair} == {column}


def _using_problems(joins: _Joins, using: re.Match[str], clause: _JoinClause) -> list[str]:
    """Each ``USING (column)`` must be a join on the join path."""
    problems = []
    for column in (_bare(c).lower() for c in using.group(1).split(",")):
        if not any(_is_using_pair(pair, clause.joined, column) for pair in joins.known):
            problems.append(f"JOIN {clause.shown}: USING ({column}) is not a join on the join path")
    return problems


def _is_derived(joins: _Joins, clause: _JoinClause) -> bool:
    """True if the JOIN brings in, or its ON reads, a name that is not a linked table."""
    if clause.joined not in joins.linked:
        return True
    for name in re.findall(rf"({_NAME})\s*\.\s*{_NAME}", clause.cond):
        if joins.sources.get(_bare(name).lower(), _bare(name).lower()) not in joins.linked:
            return True
    return False


def _on_problems(joins: _Joins, clause: _JoinClause, seen: set[int]) -> list[str]:
    """Each ``a.x = b.y`` in the ON is a known join, and one of them ties the joined table.
    Adds the position of every pair read here to ``seen``."""
    problems = []
    ties = False
    for m in _PAIR_RE.finditer(clause.cond):
        seen.add(clause.start + m.start())
        a, b = joins.side(m.group(1), m.group(2)), joins.side(m.group(4), m.group(5))
        if a[0] == b[0]:
            continue                     # two columns of one table: a filter, not a join
        text = " ".join(joins.sql[clause.start + m.start():clause.start + m.end()].split())
        if m.group(3) not in ("=", "=="):
            problems.append(f"join condition {text} is not an equality")
        elif not joins.is_known(a, b):
            problems.append(f"join {text} is not on the join path")
        elif clause.joined in (a[0], b[0]):
            ties = True
    # A WITH name or a sub-select is not on the join path: joining one ("JOIN latest ON
    # substr(orders.order_date, 1, 7) = latest.m") is a filter, read where it was written.
    if not ties and not problems and not _is_derived(joins, clause):
        problems.append(f"JOIN {clause.shown}: its ON does not tie the joined table to another "
                        "table by a join on the join path")
    return problems


def _one_join_problems(joins: _Joins, join: re.Match[str], seen: set[int]) -> list[str]:
    """What is wrong with one JOIN: its kind, its USING, or its ON."""
    kind = " ".join(join.group(1).upper().split())
    clause = _join_clause(joins, join)
    if "NATURAL" in kind or "CROSS" in kind:
        return [f"{kind} JOIN is not allowed; join with ON along the join path"]
    using = _USING_RE.search(clause.cond)
    if using:
        return _using_problems(joins, using, clause)
    if not re.search(r"\bON\b", clause.cond, re.IGNORECASE):
        return [f"JOIN {clause.shown}: no ON condition"]
    return _on_problems(joins, clause, seen)


def _pair_problems_outside_on(joins: _Joins, seen: set[int]) -> list[str]:
    """The same rule for column = column between two tables outside any ON (WHERE, HAVING)."""
    problems = []
    for m in _PAIR_RE.finditer(joins.masked):
        if m.start() in seen:
            continue
        a, b = joins.side(m.group(1), m.group(2)), joins.side(m.group(4), m.group(5))
        if a[0] == b[0]:
            continue
        text = " ".join(joins.sql[m.start():m.end()].split())
        if m.group(3) in ("=", "==") and not joins.is_known(a, b):
            problems.append(f"join {text} is not on the join path")
    return problems


def join_problems(sql: str, link_result: Any) -> list[str]:
    """What is wrong with the joins in ``sql``, in words a repair turn can act on."""
    joins = _read_joins(sql, link_result)
    problems: list[str] = []
    if _COMMA_FROM_RE.search(joins.masked):
        problems.append("tables are joined with a comma; write JOIN ... ON along the join path")
    seen: set[int] = set()
    for join in _JOIN_RE.finditer(joins.masked):
        problems += _one_join_problems(joins, join, seen)
    problems += _pair_problems_outside_on(joins, seen)
    problems = list(dict.fromkeys(problems))
    if problems:
        path = "; ".join(f"{j.left_table}.{j.left_column} = {j.right_table}.{j.right_column}"
                         for j in link_result.join_path) or "none: this question needs one table"
        problems[-1] += f" (the join path is: {path})"
    return problems


# --- the condition guard: each resolved filter, date and measure on its own column -----------
# The literal check (sql_writer.missing_requirements) proves the resolved values are written in
# the SQL. It does not prove they filter anything: "WHERE 'California' = 'California'" holds the
# literal and filters nothing, and "SUM(TotalProductCost) AS internet_sales" reports another
# measure under the metric's name. Both returned a wrong number that passed every check
# (red-team dev set, 17 Dec 2026: tm-05, tm-06). These three rules hold each value to its column.

def _col_ref(column: str) -> str:
    """``Table.Column`` as a pattern: the column, with or without a table name or alias, in
    any of SQLite's quotes, optionally inside one function call (``date(f.OrderDate)``)."""
    bare = re.escape(column.split(".", 1)[-1])
    ref = rf'(?:{_NAME}\s*\.\s*)?["`\[]?(?i:{bare})["`\]]?'
    return rf"(?:\w+\s*\(\s*{ref}(?:\s*,[^()]*)?\s*\)|{ref})"


def _lit(value: str) -> str:
    return re.escape("'" + str(value).replace("'", "''") + "'")


def filter_problems(sql: str, link_result: Any) -> list[str]:
    """Every resolved filter value is compared with its own column: ``col = 'v'``,
    ``'v' = col`` or ``col IN (..., 'v', ...)``."""
    out = []
    for f in getattr(link_result, "filters", None) or []:
        col = _col_ref(f["column"])
        for v in f["values"]:
            lit = _lit(v)
            pats = [rf"{col}\s*(?:==?|LIKE)\s*{lit}", rf"{lit}\s*==?\s*{col}",
                    rf"{col}\s+IN\s*\(\s*(?:'(?:[^']|'')*'\s*,\s*)*{lit}"]
            if not any(re.search(p, sql, re.IGNORECASE) for p in pats):
                out.append(f"filter {f['column']} = '{v}' is not a condition on that column")
    return out


def time_problems(sql: str, link_result: Any) -> list[str]:
    """The resolved dates bound the metric's time column: ``col BETWEEN 'start' AND 'end'``,
    or ``col >= 'start'`` and ``col <= 'end'``."""
    tr = getattr(link_result, "time_range", None)
    if not tr or not tr.get("column"):
        return []
    col, s, e = _col_ref(tr["column"]), _lit(tr["start"]), _lit(tr["end"])
    between = rf"{col}\s+BETWEEN\s+{s}\s+AND\s+{e}"
    pair = (rf"{col}\s*>=?\s*{s}", rf"{col}\s*<=?\s*{e}")
    if re.search(between, sql, re.IGNORECASE) or all(re.search(p, sql, re.IGNORECASE)
                                                     for p in pair):
        return []
    return [f"time range {tr['start']}..{tr['end']} is not a condition on {tr['column']}"]


_AGG_CALL_RE = re.compile(r"\b(?:SUM|COUNT|AVG|TOTAL|MIN|MAX)\s*\(", re.IGNORECASE)
_REF_RE = re.compile(r"\b[A-Za-z_]\w*\.([A-Za-z_]\w*)\b")


def _aggregated(text: str) -> str:
    """The text inside every aggregate call (brackets balanced), joined."""
    out, masked = [], _mask(text)
    for m in _AGG_CALL_RE.finditer(masked):
        depth, i = 1, m.end()
        while i < len(masked) and depth:
            depth += {"(": 1, ")": -1}.get(masked[i], 0)
            i += 1
        out.append(masked[m.end():i - 1])
    return " ".join(out)


def measure_problems(sql: str, link_result: Any, claimed: list[str] | None = None) -> list[str]:
    """Each metric the SQL claims (in ``claimed``, the model's ``uses_metrics``, or as a select
    alias ``AS <metric>``) aggregates the columns its governed expression aggregates
    (``SUM(FactInternetSales.SalesAmount)``): the SQL must aggregate each of them too."""
    got = _aggregated(sql).lower()
    out = []
    for name in getattr(link_result, "metrics", None) or []:
        said = name in (claimed or []) or re.search(rf'\bAS\s+["`\[]?{re.escape(name)}\b', sql,
                                                     re.IGNORECASE)
        if not said:
            continue
        expr = (link_result.metric_definitions.get(name) or {}).get("expression", "")
        need = sorted({c for c in _REF_RE.findall(_aggregated(expr))})
        miss = [c for c in need if not re.search(rf"\b{re.escape(c.lower())}\b", got)]
        if miss:
            out.append(f"metric {name} must aggregate {', '.join(miss)} as "
                       f"{' '.join(expr.split())}")
    return out
