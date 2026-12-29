"""Question → SQL → rows, with the LLM confined to writing the SQL text.

    g = build_schema_graph(db)
    lr = link(question, g)                         # deterministic, no LLM
    w = write_sql(question, lr, provider)          # ONE structured call, linked subset only
    rows = execute(db, w, lr)                      # read-only, row cap, linked tables only

``write_sql`` shows the model only ``LinkResult.subset()``: the linked tables and columns,
the join path, and the governed metric definitions. It must answer with ``SQLAnswer``
(``sql``, ``uses_metrics``, ``rationale``). The answer is refused (``SQLRefused``) unless:

1. the SQL passes ``spec.validate_sql``: one ``SELECT``/``WITH``, no ``;``, no comments,
   no write or DDL keyword (the same guard as a report spec);
2. every name in ``uses_metrics`` is a metric the link returned;
3. every join in the SQL is a join on the link's join path (``sql_guard.join_problems``): a
   wrong pair of key columns between two linked tables reads allowed tables, keeps every
   filter and still returns wrong numbers;
4. the SQL applies what was resolved in code before the model was called: every value filter
   (``'Mountain-200 Black, 38'``) and both dates of the time range appear in it as literals.
   A miss gets one repair round-trip that names what is missing, then it is refused. This
   catches the silent failure where the model drops a filter and answers a bigger question.
   The same holds for a time grouping resolved in code ("by year": ``group_by_time``): its
   expression must be in the SQL and the SQL must have a GROUP BY, or "by year" was dropped.

``execute`` then runs it through ``query.run_query``: read-only URI, ``PRAGMA query_only``,
the 200-row cap, and a SQLite authorizer that lets it read only the linked tables.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from agentic_reporting.agents.sales_chat.sql_guard import (
    filter_problems,
    join_problems,
    measure_problems,
    time_problems,
)
from agentic_reporting.agents.sales_chat.timeframe import GRAIN_SQL
from agentic_reporting.core import progress
from agentic_reporting.core.providers.base import Provider
from agentic_reporting.data.query import QueryResult, run_query
from agentic_reporting.data.schema_graph import LinkResult
from agentic_reporting.data.spec import UnsafeSQL, validate_sql

SQL_MAX_TOKENS = 700
MIN_CONFIDENCE = 0.5
QUESTION_MARKER = "QUESTION:"
SUBSET_MARKER = "LINKED_SCHEMA_JSON:"
REPAIR_MARKER = "REPAIR:"

SYSTEM_PROMPT = """You write one SQLite query that answers a business question.

You see only part of the schema: the tables, columns, join path and governed metrics that
schema linking selected for this question. Rules, in order of importance:
1. Use only the listed tables and columns. Join only along the listed join path.
2. For a governed metric, write its expression in full, exactly as given, then AS and the
   metric's name: ROUND(SUM(orders.revenue), 2) AS net_revenue. The metric's name is not
   a column. Never redefine a metric. List every metric you used in uses_metrics by its
   name only, for example ["net_revenue"].
3. If time_range is given, filter the metric's time column with exactly
   <time_column> BETWEEN '<start>' AND '<end>' (dates are 'YYYY-MM-DD' text). Otherwise
   "last month" or "latest month" means the latest calendar month present in the data:
   MAX(substr(<time_column>, 1, 7)) over the metric's time column.
4. If filters are given, apply every one exactly as written: <column> = '<value>', or
   <column> IN ('<v1>', '<v2>') for several values. Never change the spelling of a value.
5. One statement: SELECT, or WITH ... SELECT. No semicolons, no comments, no writes.
6. Return few columns: the dimension the question asks about, then the metric value.
   If group_by is given, group by each of those columns. If group_by_time is given, copy
   its "select" text into SELECT and its "group_by" text into GROUP BY, exactly as written.
   For "which ... most/highest", ORDER BY the metric DESC LIMIT 1; for "top N", LIMIT N.
7. If compare_periods is true, code runs your query once for each of two periods and
   compares the results itself. Return totals for the whole time_range. Never put the time
   column, a month, a quarter or a year in SELECT or GROUP BY. Group only by a product or
   place the question asks for.

Respond with ONLY a JSON object: {"sql": "<one SELECT>", "uses_metrics": ["<metric>", ...],
"rationale": "<one sentence>"}"""


class SQLAnswer(BaseModel):
    sql: str = Field(min_length=1)
    uses_metrics: list[str] = Field(default_factory=list)
    rationale: str = ""


class SQLRefused(ValueError):
    """The provider's SQL broke a rule; it was not executed."""


@dataclass
class WrittenSQL:
    sql: str
    uses_metrics: list[str]
    rationale: str
    provider: str
    model: str
    cost_usd: float
    input_tokens: int = 0
    output_tokens: int = 0
    repaired: bool = False
    repair_reasons: list[str] = field(default_factory=list)
    first_sql: str | None = None
    code_fixes: list[str] = field(default_factory=list)   # what code added to the model's SQL


def sql_literal(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def metric_name(entry: str, link_result: LinkResult) -> str:
    """A ``uses_metrics`` entry as a metric name. Some models list the expression instead
    ("ROUND(SUM(x), 2) AS internet_sales"); only an exact linked expression is mapped back."""
    e = " ".join(entry.split())
    for name, d in link_result.metric_definitions.items():
        expr = " ".join(d["expression"].split())
        if e in (name, expr, f"{expr} AS {name}"):
            return name
    return entry


_EXPR_TOKEN_RE = re.compile(r"\{col\}|'[^']*'|[A-Za-z_]\w*|\d+|\S")
_GROUP_BY_RE = re.compile(r"\bGROUP\s+BY\b", re.IGNORECASE)


def grain_pattern(template: str, column: str) -> re.Pattern[str]:
    """``substr({col}, 1, 4)`` as a pattern: any spacing, any case for names, the time column
    with or without its table or an alias (``f.OrderDate``); quoted text exactly as written."""
    col = re.escape(column.split(".", 1)[1])
    parts = []
    for tok in _EXPR_TOKEN_RE.findall(template):
        if tok == "{col}":
            parts.append(rf'(?:"?\w+"?\s*\.\s*)?"?(?i:{col})"?')
        elif tok[0].isalpha() or tok[0] == "_":
            parts.append(f"(?i:{re.escape(tok)})")
        else:
            parts.append(re.escape(tok))
    return re.compile(r"\s*".join(parts))


def missing_requirements(sql: str, link_result: LinkResult,
                         claimed: list[str] | None = None) -> list[str]:
    """Resolved filters, dates and time grouping the SQL does not contain. ``claimed``: the
    metrics the model says the SQL computes (its ``uses_metrics``)."""
    missing = []
    for f in link_result.filters:
        for v in f["values"]:
            if sql_literal(v) not in sql:
                missing.append(f"filter {f['column']} = {sql_literal(v)}")
    tr = link_result.time_range
    if tr:
        for k in ("start", "end"):
            if sql_literal(tr[k]) not in sql:
                missing.append(f"time range {k} {sql_literal(tr[k])} on {tr['column']}")
    tg = link_result.time_grain
    if tg and not grain_grouped(sql, tg):
        missing.append(f"group by {tg['unit']}: {tg['expression']} AS {tg['alias']} in SELECT "
                       "and in GROUP BY")
    # every join must be one the schema graph has (sql_guard; ADR-0034, defect a)
    missing += [f"the join path: {p}" for p in join_problems(sql, link_result)]
    # each value on its own column, and the metric's own measure (sql_guard; ADR-0034)
    # Only for SQL that is safe to run at all: an unsafe statement is refused without a repair.
    if not missing and _is_safe(sql):
        missing += (filter_problems(sql, link_result) + time_problems(sql, link_result)
                    + measure_problems(sql, link_result, claimed))
    return missing


def _is_safe(sql: str) -> bool:
    try:
        validate_sql(sql)
    except UnsafeSQL:
        return False
    return True


# --- the time grouping, applied by code ----------------------------------------------------
# "By year" is decided in code (timeframe.time_grain), so code also makes sure the SQL has it.
# A model that leaves it out (gemma-3-12b on dev, 9 Dec 2026, even after a repair turn) gets
# it added: ``<expression> AS <alias>`` in SELECT and the expression in GROUP BY. Only for one
# plain SELECT (no WITH, UNION or sub-select), where the clauses can be found without a parser;
# anything else keeps the repair turn and is refused if the grouping is still missing.

_STRING_RE = re.compile(r"'(?:[^']|'')*'")
_HEAD_RE = re.compile(r"\s*SELECT\s+(?:DISTINCT\s+)?", re.IGNORECASE)
_NOT_PLAIN_RE = re.compile(r"\b(?:WITH|UNION|INTERSECT|EXCEPT)\b|\(\s*SELECT\b", re.IGNORECASE)
_FROM_RE = re.compile(r"\bFROM\b", re.IGNORECASE)
_CLAUSE_RE = re.compile(r"\b(GROUP\s+BY|HAVING|ORDER\s+BY|LIMIT)\b", re.IGNORECASE)
_AGG_RE = re.compile(r"\b(?:SUM|COUNT|AVG|MIN|MAX|TOTAL|GROUP_CONCAT)\s*\(", re.IGNORECASE)
_POS_RE = re.compile(r"^(\d+)(\s+(?:ASC|DESC))?$", re.IGNORECASE)
_ALIAS_RE = re.compile(r'\bAS\s+"?(\w+)"?\s*$', re.IGNORECASE)


@dataclass
class _Select:
    head: str                          # "SELECT " or "SELECT DISTINCT "
    items: list[str]                   # the select list, split at top-level commas
    body: str                          # FROM ... WHERE ...
    clauses: list[list[str]]           # [["GROUP BY", "1, 2"], ["ORDER BY", "2 DESC"], ...]

    def sql(self) -> str:
        out = self.head + ", ".join(self.items) + " " + self.body.strip()
        return out + "".join(f" {kw} {text.strip()}" for kw, text in self.clauses)


def _split_top(text: str) -> list[str]:
    """Split at commas outside brackets and quotes: "substr(d, 1, 4), 2" → two items."""
    out: list[str] = []
    cur: list[str] = []
    depth, quoted = 0, False
    for ch in text:
        if ch == "'":
            quoted = not quoted
        elif not quoted and ch in "()":
            depth += 1 if ch == "(" else -1
        elif not quoted and ch == "," and depth == 0:
            out.append("".join(cur).strip())
            cur = []
            continue
        cur.append(ch)
    out.append("".join(cur).strip())
    return out


def _parse(sql: str) -> _Select | None:
    """One plain SELECT split into its parts, or None (WITH, UNION, a sub-select)."""
    s = sql.strip()
    masked = _STRING_RE.sub(lambda m: "'" + "x" * (len(m.group(0)) - 2) + "'", s)
    head = _HEAD_RE.match(masked)
    if not head or _NOT_PLAIN_RE.search(masked):
        return None
    frm = _FROM_RE.search(masked, head.end())
    if not frm:
        return None
    marks = list(_CLAUSE_RE.finditer(masked, frm.start()))
    clauses = [[" ".join(k.group(1).upper().split()),
                s[k.end():marks[i + 1].start() if i + 1 < len(marks) else len(s)]]
               for i, k in enumerate(marks)]
    return _Select(s[:head.end()], _split_top(s[head.end():frm.start()]),
                   s[frm.start():marks[0].start() if marks else len(s)], clauses)


def _grain_index(sel: _Select, pat: re.Pattern[str]) -> int | None:
    return next((i for i, it in enumerate(sel.items)
                 if pat.search(it) and not _AGG_RE.search(it)), None)


def _is_grouped(sel: _Select, i: int, pat: re.Pattern[str]) -> bool:
    """GROUP BY names the grain item: by its expression, its alias or its position."""
    group = next((t for kw, t in sel.clauses if kw == "GROUP BY"), None)
    if group is None:
        return False
    refs = {str(i + 1)}
    if m := _ALIAS_RE.search(sel.items[i]):
        refs.add(m.group(1).lower())
    return any(pat.search(x) or x.strip('"').lower() in refs for x in _split_top(group))


def grain_grouped(sql: str, tg: dict[str, Any]) -> bool:
    """The time grouping is in SELECT and in GROUP BY (a plain SELECT is read clause by
    clause; anything else only needs the expression and a GROUP BY somewhere)."""
    pat = grain_pattern(GRAIN_SQL[tg["unit"]], tg["column"])
    sel = _parse(sql)
    if sel is None:
        return bool(pat.search(sql) and _GROUP_BY_RE.search(sql))
    i = _grain_index(sel, pat)
    return i is not None and _is_grouped(sel, i, pat)


def _renumber(sel: _Select, moved: dict[int, int]) -> None:
    """Positions in GROUP BY and ORDER BY follow their items (1-based, old → new)."""
    def one(item: str) -> str:
        m = _POS_RE.match(item.strip())
        if not m or int(m.group(1)) not in moved:
            return item
        return f"{moved[int(m.group(1))]}{m.group(2) or ''}"
    for c in sel.clauses:
        if c[0] in ("GROUP BY", "ORDER BY"):
            c[1] = ", ".join(one(x) for x in _split_top(c[1]))


def add_time_grain(sql: str, tg: dict[str, Any]) -> tuple[str, list[str]]:
    """The SQL with the time grouping added where the model left it out, and what was added.
    Unchanged (and nothing added) when it is already there or the SQL is not one plain SELECT.
    The period goes after the names and before the first number: (category, year, sales)."""
    pat = grain_pattern(GRAIN_SQL[tg["unit"]], tg["column"])
    sel = _parse(sql)
    if sel is None:
        return sql, []
    expr, alias = tg["expression"], tg["alias"]
    fixes: list[str] = []
    i = _grain_index(sel, pat)
    if i is None:
        old = list(range(len(sel.items)))            # old index of each item, in order
        # "SELECT category, total_sales, year": a "year" that is no column is replaced
        bare = next((k for k, it in enumerate(sel.items) if it.strip('"').lower() == alias), None)
        if bare is not None:
            del sel.items[bare], old[bare]
        i = next((k for k, it in enumerate(sel.items) if _AGG_RE.search(it)), len(sel.items))
        sel.items.insert(i, "")
        old.insert(i, bare if bare is not None else -1)
        _renumber(sel, {o + 1: n + 1 for n, o in enumerate(old) if o >= 0})
        sel.items[i] = f"{expr} AS {alias}"
        fixes.append(f"SELECT {expr} AS {alias}")
    if not _is_grouped(sel, i, pat):
        group = next((c for c in sel.clauses if c[0] == "GROUP BY"), None)
        if group is not None:
            group[1] = group[1].strip() + f", {expr}"
        elif all(_AGG_RE.search(it) for k, it in enumerate(sel.items) if k != i):
            sel.clauses.insert(0, ["GROUP BY", expr])     # a total becomes a total per period
        else:
            return sql, []                # other columns, no GROUP BY: not ours to guess
        fixes.append(f"GROUP BY {expr}")
    return (sel.sql(), fixes) if fixes else (sql, [])


def metric_expressions(sql: str, link_result: LinkResult) -> tuple[str, list[str]]:
    """A select item that is only a linked metric's NAME ("SELECT category, total_sales")
    becomes the governed expression AS that name: the name is not a column, and the
    expression is the one definition (specs/metrics.yaml), so code can write it exactly."""
    sel = _parse(sql)
    if sel is None:
        return sql, []
    defs = {n.lower(): (n, d["expression"]) for n, d in link_result.metric_definitions.items()}
    fixes = []
    for k, it in enumerate(sel.items):
        if (hit := defs.get(it.strip('"').lower())) is not None:
            sel.items[k] = f"{hit[1]} AS {hit[0]}"
            fixes.append(sel.items[k])
    return (sel.sql(), fixes) if fixes else (sql, [])


def _code_fixes(answer: SQLAnswer, link_result: LinkResult) -> list[str]:
    """Code's fixes to the model's SQL, each said in words (shown with the answer)."""
    out = []
    answer.sql, fixes = metric_expressions(answer.sql, link_result)
    if fixes:
        out.append("code wrote the governed metric the SQL named as a column: "
                   + "; ".join(fixes))
    if tg := link_result.time_grain:
        answer.sql, fixes = add_time_grain(answer.sql, tg)
        if fixes:
            out.append(f"code added the {tg['unit']} grouping the SQL left out: "
                       + "; ".join(fixes))
    if tr := link_result.time_range:
        answer.sql, fixes = set_time_range(answer.sql, tr)
        if fixes:
            out.append("code set the dates to the resolved time range: " + "; ".join(fixes))
    if link_result.dimensions or link_result.time_grain:
        answer.sql, fixes = drop_unasked_limit(answer.sql, link_result.question)
        if fixes:
            out.append("code removed " + fixes[0] + ": the question asks for every row, "
                       "not a top or bottom few")
    return out


_DATE_LIT = r"'(\d{4}-\d{2}-\d{2}(?:[ T][0-9:.]+)?)'"


def set_time_range(sql: str, tr: dict[str, Any]) -> tuple[str, list[str]]:
    """Code owns the dates. A model that writes its own idea of "last month" (gemma-3-12b,
    10 Dec 2026: calendar December where the time rule says the data's last month, January to
    the 28th) kept it after the repair and the answer was refused. When the SQL has exactly
    one ``<time column> BETWEEN '<date>' AND '<date>'``, code puts the resolved dates in it.
    Any other shape is left to the check and the repair, as before."""
    table, col = tr["column"].split(".", 1)
    name = rf'(?:"?{re.escape(table)}"?\.)?"?{re.escape(col)}"?'
    pat = re.compile(rf"({name}\s+BETWEEN\s+){_DATE_LIT}(\s+AND\s+){_DATE_LIT}", re.I)
    hits = list(pat.finditer(sql))
    if len(hits) != 1:
        return sql, []
    m = hits[0]
    if (m.group(2), m.group(4)) == (str(tr["start"]), str(tr["end"])):
        return sql, []
    new = f"{m.group(1)}{sql_literal(tr['start'])}{m.group(3)}{sql_literal(tr['end'])}"
    return (sql[:m.start()] + new + sql[m.end():],
            [f"{m.group(2)}..{m.group(4)} -> {tr['start']}..{tr['end']}"])


_RANKING_RE = re.compile(r"\b(?:top|bottom|first|best|worst|most|least|highest|lowest|largest|"
                         r"smallest|biggest|max(?:imum)?|min(?:imum)?|leading|rank\w*|which)\b",
                         re.IGNORECASE)


def drop_unasked_limit(sql: str, question: str) -> tuple[str, list[str]]:
    """A breakdown ("sales by category by year") asks for every row. A LIMIT the question did
    not ask for (no top, most, highest, which ...) cuts the answer to one row that reads like
    the whole answer (gemma-3-12b on dev, 9 Dec 2026: "LIMIT 1"); code removes it."""
    sel = _parse(sql)
    if sel is None or _RANKING_RE.search(question):
        return sql, []
    limit = next((c for c in sel.clauses if c[0] == "LIMIT"), None)
    if limit is None:
        return sql, []
    sel.clauses.remove(limit)
    return sel.sql(), [f"LIMIT {limit[1].strip()}"]


ONE_PERIOD_NOTE = ("NOTE: write the query for ONE period only, the time_range below. Do not "
                   "write a second period. Ignore the words that compare (vs, last year, same "
                   "period, previous): other code handles them.")


def user_message(question: str, link_result: LinkResult) -> str:
    return "\n".join([
        QUESTION_MARKER,
        question.strip(),
        *([ONE_PERIOD_NOTE] if link_result.compare_periods else []),
        "",
        SUBSET_MARKER,
        json.dumps(link_result.subset(), sort_keys=True),
    ])


def _ask(provider: Provider, messages: list[dict]) -> tuple[SQLAnswer, Any]:
    resp = provider.complete(system=SYSTEM_PROMPT, messages=messages,
                             max_tokens=SQL_MAX_TOKENS, schema=SQLAnswer)
    answer = (resp.parsed if isinstance(resp.parsed, SQLAnswer)
              else SQLAnswer.model_validate_json(resp.text))
    return answer, resp


def write_sql(question: str, link_result: LinkResult, provider: Provider,
              error: tuple[str, str] | None = None) -> WrittenSQL:
    """One structured provider call over the linked subset (plus at most one repair when
    the SQL misses a resolved filter or date); raises ``SQLRefused``.

    ``error=(sql, message)``: the previous SQL failed in SQLite; the model sees the error once.
    """
    if not link_result.tables:
        raise SQLRefused("schema linking found no table for this question; no SQL written")
    messages = [{"role": "user", "content": user_message(question, link_result)}]
    if error:
        messages += [{"role": "assistant", "content": json.dumps({"sql": error[0]})},
                     {"role": "user", "content": f"{REPAIR_MARKER} SQLite rejected that SQL: "
                      f"{error[1][:300]}. Rewrite it, using only the listed tables and columns, "
                      "and return the JSON object only."}]
    answer, resp = _ask(provider, messages)
    cost, tin, tout, repaired = resp.cost_usd, resp.input_tokens, resp.output_tokens, False
    first = answer.sql
    fixes = _code_fixes(answer, link_result)
    claimed = [metric_name(u, link_result) for u in answer.uses_metrics]
    missing = missing_requirements(answer.sql, link_result, claimed)
    reasons = list(missing)
    if missing:
        repaired = True
        messages += [{"role": "assistant", "content": answer.model_dump_json()},
                     {"role": "user", "content": REPAIR_MARKER + " your SQL does not apply: "
                      + "; ".join(missing) + ". Rewrite it so it applies every one exactly, "
                      "and return the JSON object only."}]
        answer, resp = _ask(provider, messages)
        cost, tin, tout = cost + resp.cost_usd, tin + resp.input_tokens, tout + resp.output_tokens
        fixes = _code_fixes(answer, link_result)
        claimed = [metric_name(u, link_result) for u in answer.uses_metrics]
    missing = missing_requirements(answer.sql, link_result, claimed)
    try:
        sql = validate_sql(answer.sql)
    except UnsafeSQL as e:
        raise SQLRefused(f"unsafe SQL from {resp.provider}/{resp.model}: {e}") from e
    used = [metric_name(u, link_result) for u in answer.uses_metrics]
    unknown = sorted(set(used) - set(link_result.metrics))
    if unknown:
        raise SQLRefused(f"uses_metrics names metric(s) the link did not return: {unknown}")
    if missing:
        raise SQLRefused(f"the SQL does not apply {'; '.join(missing)} (after one repair)")
    return WrittenSQL(sql=sql, uses_metrics=used, rationale=answer.rationale,
                      provider=resp.provider, model=resp.model, cost_usd=cost,
                      input_tokens=tin, output_tokens=tout, repaired=repaired,
                      repair_reasons=reasons,
                      first_sql=first if repaired or fixes else None, code_fixes=fixes)


def write_and_execute(question: str, link_result: LinkResult, provider: Provider,
                      db_path: str | Path) -> tuple[WrittenSQL, QueryResult]:
    """``write_sql`` then ``execute``; a SQLite error (bad column, bad syntax) gets one repair
    turn that shows the model the error, then the question is refused."""
    with progress.stage("write_sql"):
        written = write_sql(question, link_result, provider)
    try:
        with progress.stage("run_sql"):
            return written, execute(db_path, written, link_result)
    except sqlite3.DatabaseError as e:
        err = (written.sql, str(e))
    with progress.stage("write_sql"):
        again = write_sql(question, link_result, provider, error=err)
    again.cost_usd += written.cost_usd
    again.input_tokens += written.input_tokens
    again.output_tokens += written.output_tokens
    again.repaired = True
    again.repair_reasons = [*written.repair_reasons, f"sqlite: {err[1][:120]}", *again.repair_reasons]
    again.first_sql = written.first_sql or written.sql
    try:
        with progress.stage("run_sql"):
            return again, execute(db_path, again, link_result)
    except sqlite3.DatabaseError as e:
        raise SQLRefused(f"the SQL failed in SQLite twice: {e}") from e


def execute(db_path: str | Path, written: WrittenSQL, link_result: LinkResult) -> QueryResult:
    """Run through the read-only ``query.run_query`` path, reading only the linked tables."""
    try:
        return run_query(db_path, written.sql, allowed_tables=frozenset(link_result.tables))
    except sqlite3.DatabaseError as e:
        # SQLite's wording for an authorizer denial: "access to <t>.<c> is prohibited"
        # for a read, "not authorized" for any other action.
        if "prohibited" in str(e) or "not authorized" in str(e):
            raise SQLRefused(f"SQL reads a table outside the linked subset {link_result.tables}") from e
        raise
