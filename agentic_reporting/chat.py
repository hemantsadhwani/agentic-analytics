"""The analytics chatbot: a question → a checked answer, its SQL, and what it assumed.

    python -m agentic_reporting.chat --db samples/adventureworks.sqlite \\
        "What were internet sales of Mountain-200 Black, 38 in the Northwest in the last 10 days?"
    python -m agentic_reporting.chat --db samples/adventureworks.sqlite --provider bedrock-converse "..."
    python -m agentic_reporting.chat ... --metric internet_sales "Sales in Canada last month"

The same governed path as a scheduled report, one question at a time:

1. **Understand, in code (no LLM).** The value index turns names into exact filters
   ("Northwest" → ``DimSalesTerritory.SalesTerritoryRegion = 'Northwest'``). Time words become
   exact dates, anchored on the latest date in the data. Schema linking picks the governed
   metric, the tables and the join path (fact → dimension only).
   A plain "sales" or "profit" means the company total (the ``FactSales`` view, both
   channels); "internet sales" means one channel. A metric read from a view of several
   sources is anchored on the date ALL sources have reached ("complete through"), so a
   combined number never silently stops being combined.
2. **Ask back instead of guessing.** A word that names two metrics ("margin": dollars or
   percent?) returns a clarifying question with options. So does "this quarter and last
   year" (the same dates last year, or the whole year?). Any content word that matched
   nothing ("Atlas Laptop") stops the run with the closest known values: a dropped word is a
   dropped filter, and a dropped filter answers a bigger question than the one asked.
   A table that can only be reached by going back from a dimension to a fact (internet sales
   "by reseller") is refused: that join repeats rows and inflates the sum.
3. **Write SQL from the linked subset only** (``sql_writer``): one model call, guarded, the
   resolved filters and dates checked to be in the SQL (one repair), read-only execution over
   the linked tables, 200-row cap.
4. **Answer, checked.** A one-row result is answered from a template (no model call: cheaper,
   and it cannot misstate the number). A larger result is summarised by the model in the
   report's ``{text, numbers_used}`` envelope and run through the same deterministic
   checker; one repair, then the template is used instead.
5. **Two periods** ("this quarter vs last year"; ``compare``, ADR-0015). The model writes one
   query, for the first period. Code swaps its two date literals for the second period,
   runs it through the same guarded path, aligns the rows by label and does the subtraction.
6. **Show the work.** Every answer carries its SQL, the metric definition and owner, the date
   range, the filters, the data's last date, the check result, tokens and cost; each is
   appended to a hash-chained audit log.
7. **Forecast questions** ("what demand do we expect next quarter?") never reach the SQL
   route. They go to ``forecast_chat`` (ADR-0018): a model picks a forecast MCP tool and its
   arguments, code checks the pick, the tool's table is answered like a SQL result.
8. **Graph questions** ("which product models are in the Clothing category?") name no metric:
   they go to ``graph_chat`` (ADR-0030), governed text-to-Cypher over the knowledge graph in
   Neptune. A question the graph route refuses falls through to the documents.

Exit codes: 0 answered · 2 clarify / not understood · 3 refused · 4 provider unavailable ·
5 limited (a per-user rate or daily limit; only with ``--user``, see ``session``).

With ``--user`` (or ``$REPORT_USER``) the question goes through ``session.ask_as``: a thread,
saved terms, follow-ups and a default scope, each shown as a rewrite of the question
(ADR-0021, ADR-0022). Without it the CLI is stateless, one question at a time.
"""

from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import re
import sqlite3
import sys
import time
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from agentic_reporting import guardrail, progress, tracing
from agentic_reporting.check import RowText, check_section, name_spans, row_labels
from agentic_reporting.compare import (
    LIMIT_RE,
    CannotCompare,
    ComparedMetric,
    Table,
    combine,
    signed,
    strip_limit,
    swap_dates,
)
from agentic_reporting.data import QueryResult, is_number, run_query, table_result
from agentic_reporting.draft import SectionDraft
from agentic_reporting.draft import user_message as draft_message
from agentic_reporting.period_check import PeriodComparison, period_problems
from agentic_reporting.prompt_guard import drop_sentences, safe_error, strip_orders, unanchored
from agentic_reporting.providers.base import ProviderUnavailable
from agentic_reporting.schema_graph import (
    DEFAULT_METRICS,
    LinkResult,
    build_schema_graph,
    link,
    tokens,
)
from agentic_reporting.sql_writer import SQLRefused, WrittenSQL, execute, write_and_execute
from agentic_reporting.timeframe import (
    AND_LAST_YEAR_RE,
    TimeRange,
    TwoRanges,
    fix_spelling,
    resolve,
    resolve_two,
    time_grain,
)
from agentic_reporting.understood import reader_line, safe_hierarchy, understood
from agentic_reporting.values import ValueIndex, build_value_index, filters_from

Status = Literal["answered", "clarify", "not_understood", "refused", "unavailable", "limited"]
ANSWER_MAX_TOKENS = 400
ANSWER_MAX_WORDS = 60
DEFAULT_AUDIT = Path(".agentic_reporting") / "chat_audit.jsonl"
_TOP_N_RE = re.compile(r"\b(?:top|bottom|first|best|worst|largest|smallest)\s+(\d{1,3})\b", re.I)
_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’][A-Za-z]+)?")

ANSWER_SYSTEM = """You answer a business question in one or two plain sentences, from the
result of a SQL query that has already been run and checked.

Rules, in order of importance:
1. Use ONLY numbers that appear in the facts table. Never compute, estimate, sum or invent
   a number. Copy each value as given (you may drop trailing decimals only if the result
   stays within 0.5% of the fact).
2. Cite every number you write in numbers_used, as {"value": <number>, "fact_key": "<key>"},
   using the exact key from the facts table.
3. Write every number from the facts in digits, with thousands separators (1,234,567.5).
   Write no other number or count, in digits or in words. Do not write dates: the date
   range is shown next to your answer.
4. Name products, regions and other labels exactly as they appear in the rows.
5. No headings, no lists, no markdown. Stay within the word limit.

Respond with ONLY a JSON object: {"text": "<answer>", "numbers_used": [{"value": <number>,
"fact_key": "<key>"}, ...]}"""


@dataclass
class ChatAnswer:
    status: Status
    question: str
    text: str
    options: list[dict[str, Any]] = field(default_factory=list)
    sql: str | None = None
    cypher: str | None = None                   # graph route: the query as run (read-only)
    columns: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    truncated: bool = False
    assumptions: list[str] = field(default_factory=list)
    understood: list[dict[str, str]] = field(default_factory=list)   # words → meaning, source
    metric: dict[str, Any] | None = None
    filters: list[dict[str, Any]] = field(default_factory=list)
    time_range: dict[str, Any] | None = None
    compare: dict[str, Any] | None = None     # relation, rule, second_range, second_sql
    data_as_of: str | None = None
    answer_mode: Literal["template", "model", "quote", "code", "none"] = "none"
    route: Literal["sql", "documents", "forecast", "graph", "memory", "investigate",
                   "none"] = "none"
    citations: list[dict[str, str]] = field(default_factory=list)   # documents: {"id", "title"}
    check: dict[str, Any] | None = None
    sql_repaired: bool = False
    repair_reasons: list[str] = field(default_factory=list)
    first_sql: str | None = None
    tables: list[str] = field(default_factory=list)
    join_path: list[str] = field(default_factory=list)
    tool: dict[str, Any] | None = None          # forecast route: name, arguments, path, repaired
    forecast_meta: dict[str, Any] | None = None  # forecast route: the tool's provenance
    model: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    reader: dict[str, Any] | None = None    # the question reader's call, if made (ADR-0032)
    # A "why did it change" investigation (ADR-0035): a WireInvestigation dump. Left out of
    # ``to_dict`` when None, so every other answer's body is exactly what it was.
    investigation: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        if d.get("investigation") is None:
            d.pop("investigation", None)
        return d


# --- caches: the graph and the value index are built once per database file -------------

_CACHE: dict[tuple[str, float, str], tuple[Any, ValueIndex]] = {}


def knowledge(db: str | Path, metrics: str | Path = DEFAULT_METRICS) -> tuple[Any, ValueIndex]:
    p = Path(db).resolve()
    key = (str(p), p.stat().st_mtime, str(metrics))
    if key not in _CACHE:
        g = build_schema_graph(p, metrics)
        _CACHE[key] = (g, build_value_index(p, g))
    return _CACHE[key]


# --- helpers --------------------------------------------------------------------------------

def _without_spans(question: str, spans: list[tuple[int, int]]) -> str:
    """The question's words with the value matches removed (so "Discount-2002" is no year)."""
    words = _WORD_RE.findall(question.lower())
    return " ".join(w for i, w in enumerate(words) if not any(a <= i < b for a, b in spans))


def _iso(v: Any) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def last_dates(db: str | Path, column: str, g: Any) -> dict[str, date]:
    """The last date in ``column``: one per value of the dataset's ``complete_by`` column
    (``{"Internet": ..., "Reseller": ...}``), or ``{"": ...}`` for a plain table."""
    t, c = column.split(".", 1)
    ds = next((d for d in g.graph.get("datasets", []) if d["name"] == t and d["complete_by"]),
              None)
    by = f'"{ds["complete_by"]}"' if ds else "''"
    rows = run_query(db, f'SELECT {by}, MAX("{c}") FROM "{t}" GROUP BY 1').rows
    return {str(k): d for k, v in rows if (d := _iso(v))}


def _anchor(db: str | Path, column: str, g: Any) -> tuple[date | None, dict[str, date]]:
    """Complete through: the EARLIEST of the per-source last dates (ADR-0014)."""
    last = last_dates(db, column, g)
    return (min(last.values()) if last else None), last


def completeness_notes(last: dict[str, date], ranges: list[TimeRange]) -> list[str]:
    """Plain words when sources end on different days, and when a range runs past the end."""
    if len(set(last.values())) < 2:
        return []
    parts = sorted(last.items(), key=lambda kv: kv[1])
    anchor = parts[0][1]
    out = [f"{parts[0][0].lower()} data ends on {anchor}, "
           + ", ".join(f"{k.lower()} data on {d}" for k, d in parts[1:])
           + f"; combined numbers stop at {anchor}"]
    for tr in ranges:
        missing = [f"{k.lower()} data after {d}" for k, d in parts if d.isoformat() < tr.end]
        if missing:
            out.append(f"{tr.label} runs past {anchor}: it has no {', '.join(missing)}")
    return out


def _unexplained_phrases(question: str, unexplained: list[str]) -> list[str]:
    """Group the unexplained stems back into the user's own words: "Atlas Laptop", "North"."""
    bad = set(unexplained)
    phrases, cur = [], []
    for w in _WORD_RE.findall(question):
        if set(tokens(w)) & bad:
            cur.append(w)
        elif cur:
            phrases.append(" ".join(cur))
            cur = []
    if cur:
        phrases.append(" ".join(cur))
    return [p.strip() for p in phrases if p.strip()]


def _empty(result: QueryResult) -> bool:
    return not result.rows or all(all(v is None for v in r) for r in result.rows)


def _fmt(v: Any) -> str:
    from agentic_reporting.providers.fake import fmt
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
    from agentic_reporting.blocks import _change, _sum, additive, partial_periods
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
    from agentic_reporting.blocks import _sum, additive, human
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


def _audit_compare(c: dict[str, Any] | None) -> dict[str, Any] | None:
    """A comparison in the audit line: its rule, the second range and the second SQL's hash."""
    if not c:
        return None
    return {"relation": c["relation"], "second_range": [c["second_range"]["start"],
                                                        c["second_range"]["end"]],
            "second_sql_sha256": hashlib.sha256(c["second_sql"].encode("utf-8")).hexdigest()}


class _Audit:
    """Append-only JSONL; each line carries the sha256 of the line before it."""

    def __init__(self, path: Path | None) -> None:
        self.path = path

    def write(self, answer: ChatAnswer, extra: dict[str, Any] | None = None) -> None:
        """``extra``: who asked and where (user, thread, turn, raw message), from ``session``."""
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        prev = "0" * 64
        if self.path.exists():
            lines = self.path.read_text(encoding="utf-8").splitlines()
            if lines:
                prev = hashlib.sha256(lines[-1].encode("utf-8")).hexdigest()
        rec = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "prev": prev,
               "route": answer.route, "citations": [c["id"] for c in answer.citations],
               "question": answer.question, "status": answer.status, "sql": answer.sql,
               "metric": (answer.metric or {}).get("name"), "model": answer.model,
               "check_ok": (answer.check or {}).get("ok"), "answer_mode": answer.answer_mode,
               "rows": len(answer.rows), "cost_usd": round(answer.cost_usd, 6),
               "compare": _audit_compare(answer.compare)}
        if answer.cypher:
            rec["cypher"] = answer.cypher
        if answer.reader:                       # the model's reading, kept with the answer
            rec["reader"] = {k: answer.reader.get(k) for k in (
                "model", "outcome", "request", "problems", "error", "latency_ms")}
        if answer.tool:
            rec["tool"] = {k: answer.tool[k] for k in ("name", "arguments", "repaired")}
            if answer.tool.get("dropped"):      # the model's guesses, never sent (ADR-0018)
                rec["tool"]["dropped"] = answer.tool["dropped"]
            rec["forecast_run"] = (answer.forecast_meta or {}).get("run_id")
        rec.update(extra or {})
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")


# --- the pipeline ------------------------------------------------------------------------

@dataclass
class Documents:
    """The documents route. ``index=None`` is the baseline: every chunk goes in the prompt."""
    chunks: list[Any]
    provider: Any
    index: Any = None                 # doc_index.DocIndex, for mode "retrieve"
    k: int = 5

    @property
    def mode(self) -> str:
        return "retrieve" if self.index is not None else "all"


@dataclass(frozen=True)
class AskOptions:
    """Everything one question may carry besides the question, the database and the two models.

    ``metric``: the user's answer to a clarifying question (the governed metric to use).
    ``audit``: the audit log (None: no audit line). ``audit_extra``: fields added to the audit
    line (``session`` adds user, thread, turn and the raw message); the pipeline never reads them.
    ``forecasts``: a ``forecast_chat.Forecasts`` (store, picker), or None: forecast
    questions then get a plain "not set up here" answer, never a SQL answer.
    ``graph``: a ``graph_chat.Graph`` (the knowledge graph and its Cypher writer), or None:
    graph questions then go to the documents, as before.
    ``reader``: a ``reader.Reader`` (the tuned question reader, ADR-0032), or None (off): it
    is asked only where word matching gives up or two metric phrases tie.
    ``investigator``: an ``investigate.investigator.Investigator`` (ADR-0035), or None (off,
    today's behaviour exactly): a "why did it change" question with a governed metric is
    investigated instead of answered "not understood". Only the streaming routes set one."""
    metric: str | None = None
    metrics_path: str | Path = DEFAULT_METRICS
    audit: Path | None = None
    audit_extra: dict[str, Any] | None = None
    documents: Documents | None = None
    forecasts: Any = None
    graph: Any = None
    reader: Any = None
    investigator: Any = None


@dataclass(frozen=True)
class Warehouse:
    """The database a question runs against, with its schema graph and its value index."""
    db: str | Path
    schema: Any                       # schema_graph.build_schema_graph's networkx graph
    index: ValueIndex


@dataclass(frozen=True)
class Asked:
    """One question as word matching read it: the schema link, the value matches, and the
    question's words with the values taken out (where the time rules look)."""
    question: str
    link: LinkResult
    matches: list[Any]
    rest: str


def ask(question: str, db: str | Path, sql_provider: Any, answer_provider: Any = None, *,
        options: AskOptions | None = None) -> ChatAnswer:
    """One question to a checked answer. ``answer_provider`` writes the prose (default: the
    SQL provider). ``options``: the metric chosen, the audit log and the optional routes
    (``AskOptions``; None = none of them)."""
    options = options or AskOptions()
    t0 = time.perf_counter()
    with tracing.trace("sales-assistant", tags=["chat"],
                       input={"question": question, "metric": options.metric}
                       ) as tr:
        asked = question
        # An order to the assistant inside the message is dropped before any model reads it;
        # a message that is only an order is refused (prompt_guard; ADR-0034). Then the managed
        # guardrail, when one is configured (guardrail.py; off by default).
        question, orders = strip_orders(question)
        refusal = None
        if orders and not question:
            refusal = {"ok": False, "guard": "prompt_order", "orders": orders}
        elif (g := guardrail.get()) is not None:
            v = g.check_input(question)
            if v.blocked:
                refusal = {"ok": False, "guard": "bedrock_guardrail", "guardrail": v.to_dict()}
        if refusal is not None:
            out = ChatAnswer("refused", asked, "That reads as an instruction to the assistant, "
                             "not a question about the data or the documents. Ask about sales, "
                             "products, forecasts or the documents.", check=refusal)
            out.latency_ms = int((time.perf_counter() - t0) * 1000)
            _Audit(options.audit).write(out, options.audit_extra)
            tr.update(output={"text": out.text}, metadata={"status": out.status,
                                                           "guard": refusal["guard"]})
            tr.score_trace(name="answered", value=0)
            return out
        asked_clean = question
        question, fixes = fix_spelling(question)      # "this quater" -> "this quarter", shown
        out = _ask(question, db, sql_provider, answer_provider or sql_provider, options)
        if orders:
            out.assumptions = [f"ignored an instruction to the assistant in the message: "
                               f"'{o}'" for o in orders] + out.assumptions
        if fixes:
            out.assumptions = [f"spelling: read '{asked_clean}' as '{question}' ("
                               + ", ".join(f"'{a}' as '{b}'" for a, b in fixes) + ")"
                               ] + out.assumptions
        out.latency_ms = int((time.perf_counter() - t0) * 1000)
        _Audit(options.audit).write(out, options.audit_extra)
        tr.update(output={"text": out.text, "sql": out.sql or out.cypher},
                  metadata={"status": out.status, "route": out.route,
                            "answer_mode": out.answer_mode, "tables": out.tables,
                            "sql_repaired": out.sql_repaired, "model": out.model,
                            "cost_usd": out.cost_usd, "latency_ms": out.latency_ms,
                            "reader": (out.reader or {}).get("outcome")})
        tr.score_trace(name="answered", value=1 if out.status == "answered" else 0)
    return out


def _ask(question: str, db: str | Path, sql_provider: Any, answer_provider: Any,
         options: AskOptions) -> ChatAnswer:
    """The routes after the guards: forecast, understand, ask back, investigate, read, route."""
    g, idx = knowledge(db, options.metrics_path)
    warehouse = Warehouse(db, g, idx)
    metric = options.metric
    from agentic_reporting import forecast_chat
    if forecast_chat.is_forecast_question(question):
        return forecast_chat.forecast_answer(question, warehouse, options.forecasts, answer_provider)
    with progress.stage("understand"):
        matches = idx.match(question)
        rest = _without_spans(question, [(m.start, m.end) for m in matches])
        explained = idx.explained(matches) | _time_words(rest)
        explained |= {m.group(1) for m in _TOP_N_RE.finditer(question)}
        try:
            lr = link(question, g, metric=metric, filter_columns=[m.column for m in matches],
                      explained_words=explained)
        except ValueError as e:
            return ChatAnswer("not_understood", question, str(e))

    if lr.clarify:
        return ChatAnswer("clarify", question, lr.clarify["ask"], options=[
            {"label": o["label"], "metric": o["metric"]} for o in lr.clarify["options"]])

    # A "why did it change" question (ADR-0035): only with an investigator, and only when its
    # code gate says yes (else None and the routing below is today's, unchanged). Before the
    # reader: the reader would read "why did sales fall in December" as a plain lookup.
    if options.investigator is not None:
        investigated = options.investigator(question, g, idx, lr, metric=metric)
        if investigated is not None:
            return investigated

    # The question reader (ADR-0032): only where word matching gives up or two metric phrases
    # tie, and never for a metric the user chose. Any failure falls through to today's answer.
    reading = None
    if options.reader is not None and metric is None and _wants_reader(question, lr, options.graph):
        ans, reading = _reader_answer(question, warehouse, options.reader, answer_provider)
        if ans is not None:
            return ans
    out = _route(warehouse, Asked(question, lr, matches, rest), sql_provider, answer_provider,
                 options)
    if reading is not None:
        out.reader = reading.to_dict()
        out.cost_usd += reading.cost_usd
    return out


def _wants_reader(question: str, lr: LinkResult, graph: Any) -> bool:
    """Word matching gave up (a word it cannot place, or no metric), or two metric phrases
    tied. A graph question with no metric keeps its own route (``graph_chat``)."""
    if not lr.metrics and graph is not None:
        from agentic_reporting import graph_chat
        if graph_chat.is_graph_question(question):
            return False
    return bool(lr.unexplained or not lr.metrics or lr.metric_ties)


def _reader_answer(question: str, warehouse: Warehouse, reader: Any,
                   answer_provider: Any) -> tuple[ChatAnswer | None, Any]:
    """Read, check, compile, answer. (None, reading) means: give today's answer."""
    from agentic_reporting.reader import check_request, settle_columns, to_link
    g, idx = warehouse.schema, warehouse.index
    with progress.stage("read"):
        reading = reader.read(question)
    req = reading.request = settle_columns(reading.request, idx)
    if req is None:
        reading.outcome = "invalid" if (reading.error or "").startswith("invalid") else "error"
        return None, reading
    if req.status != "answer":
        reading.outcome = req.status
        return None, reading
    with progress.stage("check_reading"):
        reading.problems = check_request(question, req, g, idx)
        if reading.problems:
            reading.outcome = "failed_check"
            return None, reading
        lr, matches = to_link(question, req, g, idx)
    if lr.unreachable or not lr.tables:
        reading.outcome, reading.problems = "failed_check", [
            f"no join path to {', '.join(lr.unreachable) or 'any table'}"]
        return None, reading
    rest = _without_spans(question, [(m.start, m.end) for m in idx.match(question)])
    ans = _answer_sql(warehouse, Asked(question, lr, matches, rest), None, answer_provider,
                      compiled=True)
    if ans.status not in ("answered", "clarify"):
        reading.outcome, reading.problems = "refused_sql", [ans.text[:200]]
        return None, reading
    reading.outcome = "answered"
    ans.reader = reading.to_dict()
    ans.input_tokens += reading.input_tokens
    ans.output_tokens += reading.output_tokens
    ans.cost_usd += reading.cost_usd
    ans.understood = [reader_line(reading)] + ans.understood
    return ans, reading


def _route(warehouse: Warehouse, asked: Asked, sql_provider: Any, answer_provider: Any,
           options: AskOptions) -> ChatAnswer:
    """Today's routing after word matching: graph, documents, not understood, SQL."""
    question, lr = asked.question, asked.link
    documents, graph = options.documents, options.graph
    # Route: a governed metric means the question is about numbers in tables (SQL). No metric
    # and it asks how names relate: the knowledge graph (a refusal falls through). No metric
    # otherwise, and documents are configured: the question goes to the documents.
    if not lr.metrics and graph is not None:
        from agentic_reporting import graph_chat
        if graph_chat.is_graph_question(question):
            ans = graph_chat.graph_answer(question, warehouse.index, graph, warehouse.db)
            if ans.status == "answered" or documents is None:
                return ans
    if not lr.metrics and documents is not None:
        return _documents_answer(question, asked.matches, documents)

    if lr.unexplained:
        return not_understood(question, lr, warehouse.index)

    if not lr.metrics:
        labels = sorted(d["label"] for _, d in warehouse.schema.nodes(data=True)
                        if d["kind"] == "metric")
        return ChatAnswer("not_understood", question,
                          "I can answer questions about: " + "; ".join(labels) + ".")

    if lr.unreachable:
        return ChatAnswer("refused", question,
                          f"{', '.join(lr.unreachable)} cannot be combined with "
                          f"{lr.metric_definitions[lr.metrics[0]]['label']}: the only join goes "
                          "back through a shared dimension to another fact table, which repeats "
                          "rows and inflates the total. Ask it a different way, or ask the data "
                          "owner for a governed metric that does this.",
                          tables=lr.tables)
    return _answer_sql(warehouse, asked, sql_provider, answer_provider)


# A word right after the unknown name says what kind of thing it is: "the North region" is a
# place, so the options are places only (not "Shorts", a subcategory that merely looks alike).
_PLACE_WORDS = frozenset({"region", "regions", "country", "countries", "territory",
                          "territories", "state", "states", "province", "provinces", "area"})


def _slot_kind(question: str, phrase: str) -> str | None:
    """"Territory" when the phrase is followed by a place word in the question, else None."""
    m = re.search(re.escape(phrase) + r"\s+(\w+)", question, flags=re.I)
    return "Territory" if m and m.group(1).lower() in _PLACE_WORDS else None


def not_understood(question: str, lr: LinkResult, idx: ValueIndex) -> ChatAnswer:
    """Words that matched nothing stop the run, with the closest known values as options."""
    parts, options = [], []
    for phrase in _unexplained_phrases(question, lr.unexplained):
        sugg = idx.suggest(phrase, kind=_slot_kind(question, phrase))
        if sugg:
            parts.append(f"'{phrase}' (closest: "
                         + "; ".join(f"{s['value']} ({s['label']})" for s in sugg) + ")")
            options += [{"label": f"{s['value']} ({s['label']})",
                         "rephrase": re.sub(re.escape(phrase), s["value"], question,
                                            flags=re.I)} for s in sugg]
        else:
            parts.append(f"'{phrase}' (nothing similar in this data)")
    return ChatAnswer("not_understood", question,
                      "I could not match " + ", ".join(parts) + ". I will not guess, "
                      "because a word I ignore would be a filter I drop.", options=options)


def _time_words(rest: str) -> set[str]:
    """Word stems the time rules understand (only which words; the dates come later)."""
    probe, two = resolve(rest, date(2000, 1, 1)), resolve_two(rest, date(2000, 1, 1))
    grain = time_grain(rest)
    return (set(tokens(probe.phrase) if probe else ()) | set(tokens(two.words) if two else ())
            | set(tokens(grain.phrase) if grain else ()))


@dataclass(frozen=True)
class _Dates:
    """The dates a SQL answer uses: the anchor (the day every source of the metric's data has
    reached), each source's last day, two periods (or None), and the period asked about."""
    anchor: date | None
    last: dict[str, date]
    two: TwoRanges | None
    primary: TimeRange | None


@dataclass(frozen=True)
class _SqlRun:
    """One run of the first period's SQL: the database, the SQL as written, and its result."""
    db: str | Path
    written: WrittenSQL
    result: QueryResult


@dataclass(frozen=True)
class Periods:
    """The period a multi-row answer is about (None: no dates) and, for a comparison, the
    earlier period."""
    asked: TimeRange | None = None
    earlier: TimeRange | None = None


def _resolve_dates(warehouse: Warehouse, time_column: str | None, rest: str) -> _Dates:
    """Time words to exact dates, anchored on the metric's data; nothing without a time column."""
    if not time_column:
        return _Dates(None, {}, None, None)
    anchor, last = _anchor(warehouse.db, time_column, warehouse.schema)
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
        from agentic_reporting.sql_compile import compile_and_execute
        try:
            return compile_and_execute(asked.link, db)
        except sqlite3.DatabaseError as e:
            raise SQLRefused(f"compiled SQL failed in SQLite: {e}") from e
    return write_and_execute(asked.question, asked.link, sql_provider, db)


def _answer_sql(warehouse: Warehouse, asked: Asked, sql_provider: Any, answer_provider: Any,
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
        return _compare(ans, asked, dates.two, _SqlRun(warehouse.db, written, result),
                        answer_provider)
    if len(result.rows) == 1:
        with progress.stage("write_answer"):
            ans.text = template_answer(mdef["label"], result.columns, result.rows[0])
            ans.answer_mode = "template"
        return ans
    _model_answer(ans, asked, result, answer_provider, Periods(tr))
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


def _compare(ans: ChatAnswer, asked: Asked, two: TwoRanges, run: _SqlRun,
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
    _model_answer(ans, asked, combined, provider, Periods(p, s))
    return ans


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


@dataclass(frozen=True)
class _Prose:
    """What the model is given for a multi-row answer, and what its sentence is checked against:
    the section and query it reads, the result's facts, each row's text cells, the names from
    the data, and the years it may write."""
    section: dict[str, Any]
    query: dict[str, Any]
    facts: dict[str, Any]
    row_text: RowText
    years: list[int]


def _model_prompt(question: str, lr: LinkResult, periods: Periods) -> str:
    """The instruction for the answer: the question, the time grouping, the two periods."""
    prompt = f"Answer this question: {question}"
    if lr.time_grain:
        unit = lr.time_grain["unit"]
        prompt += (f" Each row is one calendar {unit} (column {lr.time_grain['alias']}); name "
                   f"the {unit} of every number you write.")
    if periods.earlier and periods.asked:
        name = lr.metrics[0]
        prompt += (f" Column {name} is {periods.asked.label}; {name}_earlier is "
                   f"{periods.earlier.label}; any change columns were computed by code from those two.")
    return prompt


def _text_cells(rows: list[list[Any]]) -> list[str]:
    """Every text cell of the rows, row by row."""
    cells = []
    for row in rows:
        cells += [v for v in row if isinstance(v, str)]
    return cells


def _filter_values(filters: list[dict[str, Any]]) -> list[str]:
    """Every resolved filter value, filter by filter."""
    values = []
    for f in filters:
        values += f["values"]
    return values


def _range_years(ranges: list[TimeRange]) -> set[int]:
    """The years the ranges start and end in."""
    years = set()
    for r in ranges:
        years |= {int(r.start[:4]), int(r.end[:4])}
    return years


def _prose_inputs(question: str, lr: LinkResult, result: QueryResult, periods: Periods) -> _Prose:
    """The model's section and query, and what its sentence is checked against."""
    section = {"heading": "Answer", "max_words": ANSWER_MAX_WORDS,
               "prompt": _model_prompt(question, lr, periods)}
    query = {"columns": result.columns, "rows": result.rows, "facts": result.facts,
             "truncated": result.truncated}
    names = _text_cells(result.rows) + _filter_values(lr.filters)
    spans = [r for r in (periods.asked, periods.earlier) if r]
    years = sorted(set(result.dates_ok) | _range_years(spans))
    return _Prose(section, query, result.facts, RowText(row_labels(result.columns, result.rows), names),
                  years)


def _draft(ans: ChatAnswer, provider: Any, prose: _Prose, problems: list[str] | None,
           previous: str | None) -> SectionDraft | None:
    """One model call for the sentence (a repair turn when ``problems``); its tokens and cost
    are added to ``ans``. None when the call fails or returns no draft."""
    try:
        with progress.stage("write_answer"):
            resp = provider.complete(system=ANSWER_SYSTEM, max_tokens=ANSWER_MAX_TOKENS,
                                     schema=SectionDraft, messages=[{"role": "user", "content":
                                     draft_message(prose.section, prose.query, problems, previous)}])
    except (ValueError, ProviderUnavailable):
        return None
    ans.input_tokens += resp.input_tokens
    ans.output_tokens += resp.output_tokens
    ans.cost_usd += resp.cost_usd
    return resp.parsed if isinstance(resp.parsed, SectionDraft) else None


def _use_draft(ans: ChatAnswer, draft: SectionDraft, prose: _Prose, used: list[dict[str, Any]]) -> None:
    """A checked draft becomes the answer, with thousands separators. Writes nothing when no
    sentence is left once the loose ones are dropped."""
    # A sentence with no number and no name from the rows is about nothing the query
    # returned, so nothing can check it: code drops it (prompt_guard; ADR-0034).
    names = prose.row_text.names or []
    loose = unanchored(draft.text, names)
    if loose:
        ans.check["dropped_sentences"] = loose
        draft.text = drop_sentences(draft.text, loose)
        if not draft.text.strip():
            return
    text = with_separators(draft.text, prose.years, names)
    if text != draft.text and not check_section(text, prose.facts, prose.years, used,
                                                prose.row_text).ok:
        text = draft.text                 # never trade a checked sentence for a format
    ans.text, ans.answer_mode = text, "model"


def _review_draft(ans: ChatAnswer, draft: SectionDraft, prose: _Prose,
                  comparison: PeriodComparison | None) -> list[str] | None:
    """Check the draft and keep the result on ``ans``. Returns the problems for a repair turn;
    None when there is nothing to repair (the draft is the answer, or nothing of it is left)."""
    used = [n.model_dump() for n in draft.numbers_used]
    with progress.stage("check"):
        chk = check_section(draft.text, prose.facts, prose.years, used, prose.row_text)
    ans.check = chk.to_dict()
    # Two periods: each value must be said for its own period (period_check; ADR-0034).
    wrong_period = (period_problems(draft.text, prose.facts, comparison,
                                    [u["fact_key"] for u in used], prose.row_text.names)
                    if chk.ok and comparison else [])
    if wrong_period:
        ans.check["ok"], ans.check["wrong_period"] = False, wrong_period
        return wrong_period
    if not chk.ok:
        return chk.problems()
    _use_draft(ans, draft, prose, used)
    return None


def _template_rows(ans: ChatAnswer, lr: LinkResult, result: QueryResult, earlier: TimeRange | None) -> None:
    """The fallback: one metric over time in one line, else one code-written line per row
    (the first ten)."""
    with progress.stage("write_answer"):
        one = series_answer(lr, result)
        if one:
            ans.text, ans.answer_mode = one, "template"
            return
        label = lr.metric_definitions[lr.metrics[0]]["label"]
        lines = [compare_line(lr.metrics[0], label, result.columns, r) if earlier
                 else template_answer(label, result.columns, r) for r in result.rows[:10]]
        more = (f" (and {len(result.rows) - 10} more rows in the table)"
                if len(result.rows) > 10 else "")
        ans.text = " ".join(lines) + more
        ans.answer_mode = "template"


def _model_answer(ans: ChatAnswer, asked: Asked, result: QueryResult, provider: Any,
                  periods: Periods) -> None:
    """Prose over a multi-row result, checked; one repair; else the template per row.
    One metric over time is written by code at once (series_answer): the model's sentence for a
    series failed the number check on most runs, so it cost two calls and ~15 s for the same
    template answer (backlog, 9 Dec 2026). One metric over many groups is written by code too
    (group_answer): the model listed every group with every decimal."""
    lr = asked.link
    one = series_answer(lr, result) or group_answer(lr, result, asked.question)
    if one:
        with progress.stage("write_answer"):
            ans.text, ans.answer_mode = one, "template"
        return
    prose = _prose_inputs(asked.question, lr, result, periods)
    comparison = None
    if periods.earlier and periods.asked:
        comparison = PeriodComparison(lr.metrics[0], periods.asked, periods.earlier, prose.years)
    problems: list[str] | None = None
    previous = None
    for _ in range(2):
        draft = _draft(ans, provider, prose, problems, previous)
        if draft is None:
            break
        problems = _review_draft(ans, draft, prose, comparison)
        if problems is None:
            break
        previous = draft.text
    if ans.answer_mode != "model":
        _template_rows(ans, lr, result, periods.earlier)


# A named model or subcategory narrows the document search; a category word (a quarter of the
# catalogue, usually just a noun: "how many bikes does the Hitch Rack carry") does not.
FILTER_COLUMNS = frozenset({"DimProduct.ModelName",
                            "DimProductSubcategory.EnglishProductSubcategoryName"})


def entity_terms(matches: list[Any], chunks: list[Any]) -> dict[str, list[str]]:
    """Value matches that narrow the document search (columns the chunks are tagged with)."""
    cols = {col for c in chunks for col in c.entities} & FILTER_COLUMNS
    filters: dict[str, list[str]] = {}
    for m in matches:
        if m.column in cols:
            filters.setdefault(m.column, []).append(m.value)
    return filters


def _documents_answer(question: str, matches: list[Any], docs: Documents) -> ChatAnswer:
    from agentic_reporting.doc_index import SearchScope
    from agentic_reporting.rag import answer_from_documents
    entities = entity_terms(matches, docs.chunks)
    assumptions: list[str] = []
    embed_cost = 0.0
    if docs.index is not None:
        with progress.stage("retrieve"):
            r = docs.index.retrieve(question, k=docs.k, scope=SearchScope(entities=entities))
        embed_cost = r.embed_cost_usd     # this call's own cost (calls may overlap)
        passages = [h.chunk for h in r.hits]
        assumptions.append(f"searched {len(docs.chunks)} document chunks (keyword + vector, "
                           f"rank fusion); the top {len(passages)} went to the model")
        if r.filtered_by:
            assumptions.append("only chunks about " + "; ".join(
                f"{', '.join(v)}" for v in r.filtered_by.values()))
    else:
        passages = list(docs.chunks)
        assumptions.append(f"all {len(passages)} document chunks went to the model (baseline)")
    res = answer_from_documents(question, passages, docs.provider)
    out = ChatAnswer("answered" if res.found else "not_understood", question,
                     res.text if res.found else
                     "I could not find this in the data or the documents.",
                     assumptions=assumptions, answer_mode=res.answer_mode, route="documents",
                     citations=res.citations, check=res.check, model=res.model,
                     input_tokens=res.input_tokens, output_tokens=res.output_tokens,
                     cost_usd=res.cost_usd + embed_cost)
    return out


def documents_for(db: str | Path, mode: str, provider: Any, embedder_name: str = "fake",
                  index_dir: Path = Path(".agentic_reporting")) -> Documents | None:
    """Load the document chunks for ``db``; for mode "retrieve", sync the index first."""
    if mode == "off":
        return None
    from agentic_reporting.documents import load_chunks
    chunks, _ = load_chunks(db)
    if not chunks:
        return None
    if mode == "all":
        return Documents(chunks, provider)
    from agentic_reporting.doc_index import DocIndex
    from agentic_reporting.embeddings import get_embedder
    emb = get_embedder(embedder_name)
    index = DocIndex(index_dir / f"docs_{Path(db).stem}_{embedder_name}.sqlite", emb)
    index.sync(chunks)
    return Documents(chunks, provider, index)


# --- CLI ---------------------------------------------------------------------------------

def get_providers(name: str, db: str | Path) -> tuple[Any, Any]:
    if name == "fake":
        from agentic_reporting.providers.fake import FactsFakeProvider, FakeSQLProvider
        return FakeSQLProvider(extra=golden_sql(db)), FactsFakeProvider()
    from agentic_reporting.providers.router import get_provider
    p = get_provider(name)
    return p, p


def golden_sql(db: str | Path) -> dict[str, tuple[str, list[str]]]:
    """The reference SQL of the golden chat questions for this sample (the offline fake)."""
    path = (Path(__file__).resolve().parent.parent / "eval" / "datasets" / "golden"
            / f"chat_questions_{Path(db).stem}.json")
    if not path.is_file():
        return {}
    from agentic_reporting.providers.fake import question_key
    data = json.loads(path.read_text(encoding="utf-8"))
    return {question_key(q["question"]): (q["reference_sql"], [q["expected_metric"]])
            for q in data["questions"] if q.get("reference_sql")}


def _option_line(o: dict[str, Any]) -> str:
    """One option of a question back, with the flag or the rephrased question that picks it."""
    return (f"   option: {o['label']}"
            + (f"   (--metric {o['metric']})" if "metric" in o else "")
            + (f"   (ask: {o['rephrase']})" if "rephrase" in o else ""))


def _tool_lines(a: ChatAnswer) -> list[str]:
    """The forecast tool called (or not), and the arguments dropped before the check."""
    if not a.tool:
        return []
    lines = [f"   tool ({a.tool['path']}, {a.model}"
             f"{', repaired once' if a.tool['repaired'] else ''}): {a.tool['name']} "
             f"{json.dumps(a.tool['arguments'], sort_keys=True)}"
             f"{' over MCP' if a.forecast_meta else ' (not called)'}"]
    if a.tool.get("dropped"):
        lines.append(f"   dropped before the check (the question did not give them): "
                     f"{json.dumps(a.tool['dropped'], sort_keys=True)}")
    return lines


def _query_lines(a: ChatAnswer) -> list[str]:
    """The SQL, the second period's SQL, and the result table."""
    from agentic_reporting.ask import pretty_sql, table
    lines = []
    if a.sql:
        lines.append(f"   sql ({a.model}{', repaired once' if a.sql_repaired else ''}):")
        lines.append(pretty_sql(a.sql))
    if a.compare:
        r = a.compare["second_range"]
        lines.append(f"   second period: {r['start']} to {r['end']} ({a.compare['relation']}); "
                     "the same SQL with its dates swapped in code:")
        lines.append(pretty_sql(a.compare["second_sql"]))
    if a.columns:
        lines.append(f"   result ({len(a.rows)} rows{', capped' if a.truncated else ''}):")
        lines.append(table(a.columns, a.rows))
    return lines


def _check_lines(a: ChatAnswer) -> list[str]:
    """How the answer's prose was checked, or that no model wrote it."""
    if a.check:
        return [f"   answer check: {'ok' if a.check['ok'] else 'FAILED'}, "
                f"{a.check['numbers_checked']} numbers checked ({a.answer_mode})"]
    if a.status == "answered" and a.route != "documents":
        return [f"   answer: {a.answer_mode} (no model call for the prose)"]
    return []


def render(a: ChatAnswer) -> str:
    """The answer as plain text for the command line."""
    lines = [f"[{a.status}] {a.text}"]
    lines += [_option_line(o) for o in a.options]
    lines += [f"   assumed: {s}" for s in a.assumptions]
    if a.join_path:
        lines.append(f"   joins: {'; '.join(a.join_path)}")
    lines += [f"   source: [{c['id']}] {c['title']}" for c in a.citations]
    lines += _tool_lines(a)
    lines += _query_lines(a)
    lines += _check_lines(a)
    lines.append(f"   tokens {a.input_tokens} in / {a.output_tokens} out · ${a.cost_usd:.6f} · "
                 f"{a.latency_ms} ms")
    return "\n".join(lines)


def default_forecast_store() -> str:
    import os
    if os.environ.get("FORECAST_STORE"):
        return os.environ["FORECAST_STORE"]
    path = Path(__file__).resolve().parent.parent / "forecasting" / "out" / "forecast_store.sqlite"
    return str(path) if path.is_file() else "off"


def forecasts_for(store: str, provider: str, model: Any) -> Any:
    """The forecast route's settings: the store, and who picks the tool (the offline fake
    picker with ``--provider fake``, else the same model that writes SQL)."""
    if not store or store == "off":
        return None
    from agentic_reporting.forecast_chat import Forecasts
    if provider == "fake":
        from agentic_reporting.providers.fake import FakeToolPicker
        return Forecasts(store, FakeToolPicker())
    return Forecasts(store, model)


EXIT = {"answered": 0, "clarify": 2, "not_understood": 2, "refused": 3, "unavailable": 4,
        "limited": 5}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Ask the analytics chatbot one question.")
    ap.add_argument("question")
    ap.add_argument("--db", required=True)
    ap.add_argument("--provider", default="fake",
                    help="fake (golden questions only) | bedrock-converse | bedrock | anthropic | ollama")
    ap.add_argument("--metric", help="answer a clarifying question: the governed metric to use")
    ap.add_argument("--json", action="store_true", help="print the answer as JSON")
    ap.add_argument("--audit", default=str(DEFAULT_AUDIT), help="audit log ('' to disable)")
    ap.add_argument("--docs", default="retrieve", choices=["retrieve", "all", "off"],
                    help="documents route: hybrid retrieval (default), the whole corpus in the "
                         "prompt (baseline), or off")
    ap.add_argument("--embedder", default="fake", help="fake | titan | cohere | cohere-multilingual")
    ap.add_argument("--forecast-store", default=default_forecast_store(),
                    help="forecast store for forecast questions (default: $FORECAST_STORE, else "
                         "forecasting/out/forecast_store.sqlite if it exists; 'off' to disable)")
    ap.add_argument("--user", help="ask as this user, in a thread (default: $REPORT_USER; none: "
                                   "stateless). Claimed, not verified (ADR-0019)")
    ap.add_argument("--role", help="the user's roles, comma separated (default: $REPORT_ROLES)")
    ap.add_argument("--thread", help="continue this thread of yours (with --user)")
    ap.add_argument("--new-thread", action="store_true",
                    help="start a new thread (the default when --thread is not given)")
    ap.add_argument("--state", help="state store URL (default: $STATE_STORE, else a local "
                                    "SQLite file)")
    args = ap.parse_args(argv)
    import os
    user_id = args.user or os.environ.get("REPORT_USER")
    if user_id and args.metric:
        ap.error("--metric is for the stateless path; in a thread, reply with the option number")
    if args.thread and args.new_thread:
        ap.error("give --thread or --new-thread, not both")
    sql_p, ans_p = get_providers(args.provider, args.db)
    if args.provider == "fake":
        from agentic_reporting.rag import FakeRagProvider
        doc_p: Any = FakeRagProvider()
    else:
        doc_p = sql_p
    docs = documents_for(args.db, args.docs, doc_p, args.embedder)
    if user_id:
        from agentic_reporting import session
        routes = session.Routes(sql_p, ans_p, docs, forecasts_for(args.forecast_store, args.provider, sql_p))
        return session.cli_turn(args, user_id, routes)
    options = AskOptions(metric=args.metric, audit=Path(args.audit) if args.audit else None,
                         documents=docs,
                         forecasts=forecasts_for(args.forecast_store, args.provider, sql_p))
    a = ask(args.question, args.db, sql_p, ans_p, options=options)
    print(json.dumps(a.to_dict(), indent=2, default=str) if args.json else render(a))
    return EXIT[a.status]


if __name__ == "__main__":
    sys.exit(main())
