"""Typed blocks: what the web console draws for one answer (ADR-0031).

A block is data with a type and fixed fields. The service builds the blocks from the
checked answer; the page draws each one with a registered component. The page never
receives HTML, and never computes a number.

**Every number in a block is a value the answer carried, or code's arithmetic on those
values.** ``Summary``, ``Tile``, ``Bars``, ``Line``, ``Band`` and ``Table`` copy values as
returned. ``Kpis`` and ``Share`` (9 Dec 2026) add the figures a reader looks for first (the
total, the top item and its share, the latest period and its change): Python computes them
from the returned rows, never the model, and each says so (``Kpis.basis``). They are only
built for additive measures (sales, units, counts), never for ratios or percentages.

**Rules pick the chart, never the model.** The shape of the result decides the blocks; the
model's only contribution is the checked text in ``Summary``.

**Investigations (ADR-0035).** ``Plan``, ``Finding`` and ``DataNotes`` copy the answer's
``investigation`` (``agents/investigation/wire.py``) as sent: lines written by code, numbers from rows.
``blocks_from_investigation`` builds the progress snapshot (the plan and the findings so far).

    # the JSON Schema the web types are generated from
    python -m agentic_reporting.agents.sales_chat.blocks --schema
"""
from __future__ import annotations

import calendar
import json
import re
import sys
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

BLOCKS_VERSION = 1
MAX_BARS = 12            # more rows than this stay in the table; the chart shows the first 12
MAX_SERIES = 6           # a split by a second column draws at most this many series
MAX_SHARE = 6            # a share ring shows the top items; the rest fold into "Other"
BASIS = "Computed by code from the rows below"

Number = float | int


class _Block(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Summary(_Block):
    """The answer in words, who wrote them, and the check on exactly these words (8 Dec 2026).

    * ``written_by``: ``model`` (the model's sentence, which passed the checks), ``code`` (a
      template over the rows: one row, a forecast over several months, or the fallback after
      the model's sentence failed), ``quote`` (a document passage quoted as written, after the
      model's answer failed). None: the answer does not say (an older body).
    * ``checked``: the number checker's verdict on ``text``, the words shown, and nothing else.
      True only for a model sentence that passed. None when code wrote or quoted the words (the
      checker did not read them; template numbers are copied from the rows) and when the route
      has no check. False only for an older body that says nothing of who wrote the words and
      whose shown text failed; this service never shows a failed sentence.
    * ``model_text_rejected``: the model wrote a sentence, it failed the number check or the
      hedge rule after its repair, and code or a quote replaced it. That failed verdict is in
      ``Working.check``, about the sentence that was not used."""
    type: Literal["summary"] = "summary"
    text: str
    checked: bool | None = None
    written_by: Literal["model", "code", "quote"] | None = None
    model_text_rejected: bool = False


class Tile(_Block):
    """One number, and its change against the earlier period when the question compared."""
    type: Literal["tile"] = "tile"
    label: str
    value: Number | str
    measure: str | None = None       # the governed metric's label, e.g. "Total sales (USD)"
    earlier: Number | None = None
    change: Number | None = None
    change_pct: Number | None = None
    note: str | None = None          # e.g. the period: "2013-01-01 to 2013-11-29"


class Series(_Block):
    name: str
    values: list[Number | None]


class Bars(_Block):
    """One category, one measure; a second series when two periods are compared."""
    type: Literal["bars"] = "bars"
    title: str
    category: str                    # what the bars are, e.g. "Product"
    labels: list[str]
    series: list[Series] = Field(min_length=1, max_length=MAX_SERIES)
    change_pct: list[Number | None] | None = None
    measure: str | None = None
    more: int = 0                    # rows beyond MAX_BARS, shown in the table only


class Line(_Block):
    """A measure over time."""
    type: Literal["line"] = "line"
    title: str
    x_label: str
    x: list[str]
    series: list[Series] = Field(min_length=1)
    measure: str | None = None
    partial_periods: list[str] = Field(default_factory=list)  # x values ending after the data
    data_to: str | None = None                       # the data's last date, when any is partial


class Band(_Block):
    """A forecast with its interval, and the actuals where the tool returned them."""
    type: Literal["band"] = "band"
    title: str
    x_label: str
    x: list[str]
    value: list[Number | None]
    low: list[Number | None]
    high: list[Number | None]
    actual: list[Number | None] | None = None
    measure: str | None = None
    interval: str | None = None      # e.g. "80% interval", from the tool's own metadata


class Kpi(_Block):
    label: str
    value: Number | str
    note: str | None = None
    change_pct: Number | None = None


class Kpis(_Block):
    """The headline figures above a chart: total, top item, its share, latest period and its
    change. Code's arithmetic on the returned rows (see the module docstring)."""
    type: Literal["kpis"] = "kpis"
    items: list[Kpi] = Field(min_length=1, max_length=4)
    measure: str | None = None
    basis: str = BASIS


class Share(_Block):
    """Each item's part of the total, for one additive measure over 2+ items, all positive."""
    type: Literal["share"] = "share"
    title: str
    labels: list[str]
    values: list[Number]
    pct: list[Number]                # rounded to one decimal by code
    total: Number
    measure: str | None = None
    basis: str = BASIS


class NameGroup(_Block):
    label: str | None = None
    items: list[str]


class Names(_Block):
    """A list of names (a graph answer has no numbers), in groups when the rows carry a
    parent first: provinces under their country. Drawn as chips, never computed."""
    type: Literal["names"] = "names"
    title: str
    item_label: str
    group_label: str | None = None
    groups: list[NameGroup] = Field(min_length=1)


class Table(_Block):
    """The rows as returned. Every chart has this twin."""
    type: Literal["table"] = "table"
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool = False


class Source(_Block):
    id: str
    title: str


class Sources(_Block):
    """The documents an answer cites."""
    type: Literal["sources"] = "sources"
    items: list[Source]


class UnderstoodLine(_Block):
    words: str
    meaning: str
    detail: str = ""
    source: str = ""


class Check(_Block):
    """The number checker's verdict on the model's last sentence. ``used``: True when that
    sentence is the answer shown; False when it failed (the number check, or the forecast
    route's hedge rule) and code or a quote replaced it; None when the answer does not say."""
    ok: bool
    numbers_checked: int = 0
    unsupported: list[str] = []
    used: bool | None = None


class Working(_Block):
    """Show the work: how the question was read, what ran, what the checker found."""
    type: Literal["working"] = "working"
    route: str
    understood: list[UnderstoodLine] = []
    assumptions: list[str] = []
    queries: list[str] = []          # SQL or Cypher, in the order they ran
    tables: list[str] = []
    tool: dict[str, Any] | None = None          # a forecast tool pick: name, arguments, problems
    check: Check | None = None
    data_as_of: str | None = None
    model: str | None = None
    cost_usd: Number | None = None
    latency_ms: Number | None = None


class Choice(_Block):
    label: str
    question: str | None = None      # ask this instead
    metric: str | None = None        # or answer the clarifying question with this metric


class Question(_Block):
    """A clarifying question, or other ways to ask after a refusal."""
    type: Literal["question"] = "question"
    text: str
    choices: list[Choice] = []


class Notice(_Block):
    """No answer: refused, unavailable, over budget. Said plainly, never dressed as an answer."""
    type: Literal["notice"] = "notice"
    kind: Literal["refused", "unavailable", "limit", "error"]
    text: str


# --- investigations (ADR-0035): "why did it change", drawn from the WireInvestigation -----------
#
# Copied from the answer's ``investigation`` (``agents/investigation/wire.py``), never computed here.
# The plan and the findings' lines are written by code; the summary above them is the checked
# words. A progress snapshot (status ``working``) carries the plan and the findings so far
# only: no summary, no data notes, nothing the checker has not passed.

AgentName = Literal["sales", "forecast", "documents", "relationships"]


class PlanTask(_Block):
    """One lane of the plan: one agent, one ask, its own steps as it takes them."""
    id: str
    agent: AgentName
    label: str                        # "Sales analyst"
    ask: str
    round: Literal[1, 2] = 1          # 2: a follow-up the planner added after round 1 was checked
    status: Literal["queued", "running", "done", "failed", "skipped"] = "queued"
    steps: list[str] = []
    ms: int | None = None
    note: str = ""                    # why it failed or was skipped, in plain words


class Plan(_Block):
    """Who made the plan and why, its tasks, the run's status and its totals."""
    type: Literal["plan"] = "plan"
    status: Literal["planning", "running", "writing", "done", "partial"]
    plan_by: Literal["planner", "standard"]
    plan_note: str = ""               # why the planner was or was not asked, in plain words
    understood: list[str] = []
    tasks: list[PlanTask] = []
    model_calls: int = 0
    cost_usd: Number = 0
    ms: int = 0


class ReviewTarget(_Block):
    """A forecast finding's offer to the demand-planning agent (ADR-0036): the series and the
    months outside the band, copied from ``WireFinding.review_target``."""
    series_id: str
    periods: list[str] = Field(min_length=1, max_length=3)


class Finding(_Block):
    """What one task found. ``lines`` are written by code from the rows; ``checked`` is the
    code checker's verdict on this finding against its own rows (None: nothing to check).
    ``review_target``: only on a forecast finding outside the band while demand reviews are on;
    absent from the snapshot otherwise (a page that does not know it ignores it)."""
    type: Literal["finding"] = "finding"
    task_id: str
    agent: AgentName
    agent_label: str
    title: str
    status: Literal["ok", "nothing", "failed", "unchecked"] = "ok"
    lines: list[str] = []
    table: Table | None = None
    sources: list[Source] = []
    queries: list[str] = []
    checked: bool | None = None
    note: str = ""
    review_target: ReviewTarget | None = Field(default=None, exclude_if=lambda v: v is None)


class DataNotes(_Block):
    """The completeness verdict (a period that runs past a source's data), written by code.
    Drawn above the findings. A page that does not know this block skips it; the same notes
    are also in ``Working.assumptions``, which every page draws."""
    type: Literal["data_notes"] = "data_notes"
    items: list[str] = Field(min_length=1)
    basis: str = "Written by code from the data's own dates"


class TraceSpan(_Block):
    """One step of the answer's trace (ADR-0037), numbers and names only: never a question's
    text, an answer, a user id or an error's message (its type only)."""
    name: str                       # "invoke_agent sales", "execute_tool governed_sql", "chat deepseek.v3.2"
    kind: Literal["agent", "tool", "model", "guardrail", "step"]
    depth: int = Field(ge=0)        # 0 = the answer itself
    start_ms: Number                # from the answer's start
    ms: Number
    error: str | None = None        # the error's type, e.g. "OperationalError"
    model: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    cost_usd: Number | None = None
    detail: str | None = None       # e.g. "task t2 · done"


class Trace(_Block):
    """The answer's own trace as a tree, built by code from the spans of this request (no
    query to AWS). Drawn under the answer; a page that does not know it skips it."""
    type: Literal["trace"] = "trace"
    trace_id: str
    total_ms: Number
    cost_usd: Number = 0
    model_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    spans: list[TraceSpan] = []     # depth-first, in start order
    truncated: int = 0              # spans left out past the cap


Block = Annotated[
    Summary | Kpis | Tile | Bars | Line | Band | Share | Names | Table | Sources | Working
    | Question | Notice | DataNotes | Plan | Finding | Trace,
    Field(discriminator="type"),
]


class AnswerState(_Block):
    """The state the AG-UI stream carries once the answer is checked (``STATE_SNAPSHOT``)."""
    version: Literal[1] = BLOCKS_VERSION
    status: str
    question: str
    thread: str | None = None
    blocks: list[Block]


def schema() -> dict[str, Any]:
    return TypeAdapter(AnswerState).json_schema()


# --- the rules: an answer body in, blocks out ----------------------------------------------------
#
# ``blocks_from_answer`` is pure: no model, no I/O, no clock. It reads the answer body the chat
# core already returns (``demo_api.public``: what ``/api/ask`` sends) and COPIES values out of it.
# It never sums, averages, rounds or subtracts. The only number it makes is ``Bars.more`` (how
# many rows the chart leaves to the table), a row count, not a measure.

NOTICE_KIND = {"refused": "refused", "unavailable": "unavailable", "limited": "limit"}
CHOICES_AFTER = {"refused": "You could ask instead:", "not_understood": "Did you mean:",
                 "unavailable": "You could ask instead:", "limited": "You could ask instead:"}
TIME_WORDS = {"year", "month", "quarter", "period", "date", "week"}
_TIME_VALUE = re.compile(r"^\d{4}(?:-\d{2}(?:-\d{2})?|-Q[1-4])?$")
_PCT = re.compile(r"(?:^|_)(?:pct|pts)$|pct$", re.I)
FORECAST_INTERVAL = "p10 to p90 (80% interval)"     # the forecast contract's interval columns


def _is_num(v: Any) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool)


def _words(column: str) -> list[str]:
    """``EnglishProductCategoryName`` → [English, Product, Category, Name]; ``total_sales`` → 2."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", column).replace("_", " ").split()


def human(column: str) -> str:
    """A column name as words, deterministically: ``EnglishProductCategoryName`` → "Product
    Category"; ``SalesTerritoryRegion`` → "Sales Territory Region"; ``month`` → "month"."""
    w = _words(column)
    if len(w) > 1 and w[0] == "English":
        w = w[1:]
    if len(w) > 1 and w[-1] == "Name":
        w = w[:-1]
    return " ".join(w) or column


def _time_by_name(column: str) -> bool:
    w = [x.lower() for x in _words(column)]
    return bool(w) and len(w) <= 2 and w[-1] in TIME_WORDS


def _classify(columns: list[str], rows: list[list[Any]]) -> dict[str, list[int]]:
    """Each column is ``time`` (by name, or every value YYYY / YYYY-MM / YYYY-MM-DD / YYYY-Qn),
    ``num`` (every value a number), ``label`` (anything else), or ``empty`` (all None)."""
    out: dict[str, list[int]] = {"time": [], "num": [], "label": [], "empty": []}
    for i, c in enumerate(columns):
        vals = [r[i] for r in rows if i < len(r) and r[i] is not None]
        if not vals:
            out["empty"].append(i)
        elif (_time_by_name(c) and all(isinstance(v, str) or (isinstance(v, int)
                                                                and not isinstance(v, bool))
                                       for v in vals)) or \
                all(isinstance(v, str) and _TIME_VALUE.match(v) for v in vals):
            out["time"].append(i)
        elif all(_is_num(v) for v in vals):
            out["num"].append(i)
        else:
            out["label"].append(i)
    return out


def _col(rows: list[list[Any]], i: int) -> list[Any]:
    return [r[i] if i < len(r) else None for r in rows]


def _varying(rows: list[list[Any]], idx: list[int]) -> list[int]:
    return [i for i in idx if len({repr(v) for v in _col(rows, i)}) > 1]


def _range_label(r: dict[str, Any] | None) -> str | None:
    if not r or not r.get("start"):
        return None
    start, end = str(r["start"]), str(r.get("end") or r["start"])
    return start if start == end else f"{start} to {end}"


def _text(v: Any) -> str:
    return "(blank)" if v is None else str(v)


def _measure(body: dict[str, Any]) -> str | None:
    """The governed metric's label; on the forecast route, the governed-metric "Understood
    as" line (units sold, forecast), else the tool's unit."""
    metric = body.get("metric") or {}
    if metric.get("label"):
        return str(metric["label"])
    for line in body.get("understood") or []:
        if line.get("source") == "governed metric" and line.get("meaning"):
            return str(line["meaning"])
    unit = (body.get("forecast_meta") or {}).get("unit")
    return str(unit) if unit else None


def _num_or_none(v: Any) -> Number | None:
    return v if _is_num(v) else None


def _compare_chart(body: dict[str, Any], columns: list[str], rows: list[list[Any]],
                   measure: str | None) -> list[Any]:
    name = (body.get("metric") or {}).get("name")
    if not name or name not in columns or f"{name}_earlier" not in columns:
        return []
    at = {c: i for i, c in enumerate(columns)}
    numeric = {name, f"{name}_earlier", "change", "change_pct", "change_pts"}
    labels = [i for i, c in enumerate(columns) if c not in numeric]
    now_label = _range_label(body.get("time_range")) or "this period"
    before_label = _range_label((body.get("compare") or {}).get("second_range")) or "earlier period"
    if len(rows) == 1:
        row = rows[0]
        value = row[at[name]]
        if not _is_num(value):
            return []
        names = [str(row[i]) for i in labels if isinstance(row[i], str)]
        if not names:
            names = [str(v) for f in body.get("filters") or [] for v in f.get("values") or []]
        change = row[at["change_pts"]] if "change_pts" in at else (
            row[at["change"]] if "change" in at else None)
        note = f"{now_label} vs {before_label}"
        if "change_pts" in at:
            note += "; change in percentage points"
        return [Tile(label=", ".join(names) or measure or human(name), value=value,
                     measure=measure, earlier=_num_or_none(row[at[f"{name}_earlier"]]),
                     change=_num_or_none(change),
                     change_pct=_num_or_none(row[at["change_pct"]]) if "change_pct" in at else None,
                     note=note)]
    if len(labels) != 1:
        return []
    lab = labels[0]
    shown = rows[:MAX_BARS]
    return [Bars(title=f"{measure or human(name)} by {human(columns[lab])}",
                 category=human(columns[lab]), labels=[_text(r[lab]) for r in shown],
                 series=[Series(name=now_label, values=[_num_or_none(r[at[name]]) for r in shown]),
                         Series(name=before_label,
                                values=[_num_or_none(r[at[f"{name}_earlier"]]) for r in shown])],
                 change_pct=[_num_or_none(r[at["change_pct"]]) for r in shown]
                 if "change_pct" in at else None,
                 measure=measure, more=max(0, len(rows) - MAX_BARS))]


def _names(columns: list[str], rows: list[list[Any]], truncated: bool) -> list[Any]:
    """Text-only rows → ``Names``: one column is one list; two columns, the first repeating,
    are groups (parent, name). Counts are code's (``Kpis``), and only for every row returned."""
    if len(rows) < 2 or any(not isinstance(v, str) for r in rows for v in r if v is not None):
        return []
    from agentic_reporting.agents.sales_chat.graph_chat import _plurals
    columns = [c.split(".")[-1].capitalize() if "." in c else c for c in columns]   # "s.name"
    if len(columns) == 1:
        items = [str(r[0]) for r in rows if r[0] is not None]
        return [Names(title=f"{human(columns[0])} ({len(items)})" if not truncated
                      else human(columns[0]), item_label=human(columns[0]),
                      groups=[NameGroup(items=items)])]
    if len(columns) != 2:
        return []
    groups: dict[str, list[str]] = {}
    for parent, name in rows:
        groups.setdefault(str(parent), []).append(str(name))
    if len(groups) == len(rows):
        return []
    out: list[Any] = []
    if not truncated:
        out.append(Kpis(items=[Kpi(label=_plurals(human(columns[1])), value=len(rows)),
                               Kpi(label=_plurals(human(columns[0])), value=len(groups))]))
    out.append(Names(title=f"{human(columns[1])} by {human(columns[0]).lower()}",
                     item_label=human(columns[1]), group_label=human(columns[0]),
                     groups=[NameGroup(label=k, items=v) for k, v in groups.items()]))
    return out


def _forecast_chart(body: dict[str, Any], columns: list[str], rows: list[list[Any]],
                    measure: str | None) -> list[Any] | None:
    """``get_forecast`` (p10, p50, p90 by period) for ONE series → ``Band``. ``forecast_vs_actual``
    (forecast_p50 and actual by period) → ``Line`` with the two. None: not a forecast shape;
    the generic rules decide."""
    at = {c: i for i, c in enumerate(columns)}
    if "period" not in at:
        return None
    series = {_text(r[at["series_id"]]) for r in rows} if "series_id" in at else {""}
    if len(series) != 1:
        return None
    sid = next(iter(series))
    x = [_text(r[at["period"]]) for r in rows]
    if {"p10", "p50", "p90"} <= set(at):
        low, high = _col(rows, at["p10"]), _col(rows, at["p90"])
        if not any(_is_num(v) for v in low + high):
            return None                          # no interval: fall back to the generic rules
        title = f"Forecast: {str(sid).replace('|', ' in ')}" if sid else "Forecast"   # "Bikes|Germany"
        return [Band(title=title, x_label="period", x=x,
                     value=[_num_or_none(v) for v in _col(rows, at["p50"])],
                     low=[_num_or_none(v) for v in low], high=[_num_or_none(v) for v in high],
                     measure=measure, interval=FORECAST_INTERVAL)]
    if {"forecast_p50", "actual"} <= set(at):
        return [Line(title=f"Forecast vs actual: {sid}" if sid else "Forecast vs actual",
                     x_label="period", x=x, measure=measure,
                     series=[Series(name="forecast (p50)",
                                    values=[_num_or_none(v) for v in _col(rows, at["forecast_p50"])]),
                             Series(name="actual",
                                    values=[_num_or_none(v) for v in _col(rows, at["actual"])])])]
    return None


# --- headline figures and shares: code's arithmetic on the returned rows (9 Dec 2026) ----------

_RATIO = re.compile(r"pct|percent|%|ratio|rate|avg|average|mean|median|share|price|per ", re.I)


def additive(column: str, measure: str | None) -> bool:
    """A measure whose values may be summed: sales, units, counts. Not a ratio, a rate, an
    average, a price or a percentage (by the column name or the governed metric's label)."""
    return not (_PCT.search(column) or _RATIO.search(human(column)) or
                (measure and _RATIO.search(measure)))


def _round(v: float) -> Number:
    r = round(v, 2)
    return int(r) if float(r).is_integer() else r


def _pct(part: float, whole: float) -> Number | None:
    return round(part / whole * 100, 1) if whole else None


def _change(now: float, before: float) -> Number | None:
    return round((now - before) / abs(before) * 100, 1) if before else None


def _sum(values: list[Any]) -> Number:
    return _round(sum(v for v in values if _is_num(v)))


def _top(labels: list[str], values: list[Number]) -> tuple[str, Number]:
    i = max(range(len(values)), key=lambda k: values[k])
    return labels[i], values[i]


def kpis_for_items(category: str, labels: list[str], values: list[Number],
                   measure: str | None) -> Kpis:
    """One measure over items: the total, the top item and its share, how many items."""
    total = _sum(values)
    name, top = _top(labels, values)
    share = _pct(top, total)
    low_name, low = min(zip(labels, values, strict=False), key=lambda p: p[1])
    items = [Kpi(label="Total", value=total, note=f"across {len(values)} items"),
             Kpi(label=f"Top: {name}", value=top,
                 note=f"{share}% of the total" if share is not None else None),
             Kpi(label=f"Smallest: {low_name}", value=low,
                 note=f"{_pct(low, total)}% of the total" if total else None)]
    return Kpis(items=items, measure=measure)


def period_end(label: str) -> str | None:
    """The last day of a period label: 2013 → 2013-12-31, 2013-02 → 2013-02-28, 2013-Q3 →
    2013-09-30, 2013-05-17 → itself. None: not a period label."""
    m = re.match(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?|-Q([1-4]))?$", label)
    if not m:
        return None
    year, month, day, q = m.groups()
    if day:
        return label
    if q:
        month = str(int(q) * 3)
    if not month:
        return f"{year}-12-31"
    last = calendar.monthrange(int(year), int(month))[1]
    return f"{year}-{int(month):02d}-{last:02d}"


def partial_periods(x: list[str], as_of: str | None) -> list[str]:
    """The periods that end after the data does: a month the data stops inside of is not a
    month's sales, so the chart marks it instead of drawing it as a collapse."""
    return [xi for xi in x if as_of and (period_end(xi) or "") > as_of]


def kpis_for_series(x: list[str], values: list[Number | None], measure: str | None,
                    summable: bool, as_of: str | None = None) -> Kpis | None:
    """One measure over time: the total over the span (summable measures only), the latest
    COMPLETE period and its change on the complete one before, the peak. A period that ends
    after the data does (``as_of``, the answer's ``data_as_of``) is partial: comparing it with
    a whole period would read as a collapse, so the tile skips it and says so."""
    points = [(xi, v) for xi, v in zip(x, values, strict=False) if _is_num(v)]
    if len(points) < 2:
        return None
    items: list[Kpi] = []
    if summable:
        items.append(Kpi(label="Total", value=_sum([v for _, v in points]),
                         note=f"{points[0][0]} to {points[-1][0]}"))
    whole = [p for p in points if not as_of or (period_end(p[0]) or "") <= as_of]
    partial = [p[0] for p in points if p not in whole]
    if len(whole) >= 2:
        (lx, lv), (px, pv) = whole[-1], whole[-2]
        note = f"vs {px}"
        if partial:
            note += f"; {', '.join(partial)} partial (data to {as_of})"
        items.append(Kpi(label=f"Latest full period ({lx})" if partial else f"Latest ({lx})",
                         value=lv, change_pct=_change(lv, pv), note=note))
    peak_x, peak_v = max(whole or points, key=lambda p: p[1])
    items.append(Kpi(label="Peak", value=peak_v, note=f"in {peak_x}"))
    return Kpis(items=items, measure=measure)


def share_block(title: str, labels: list[str], values: list[Any],
                measure: str | None) -> Share | None:
    """Each item's part of the total: 2+ items, every value a positive number; past
    ``MAX_SHARE`` the smallest fold into "Other"."""
    if len(values) < 2 or not all(_is_num(v) and v > 0 for v in values):
        return None
    pairs = sorted(zip(labels, values, strict=False), key=lambda p: -p[1])
    if len(pairs) > MAX_SHARE:
        rest = pairs[MAX_SHARE - 1:]
        pairs = pairs[:MAX_SHARE - 1] + [(f"Other ({len(rest)})", _sum([v for _, v in rest]))]
    total = _sum([v for _, v in pairs])
    return Share(title=title, labels=[p[0] for p in pairs], values=[p[1] for p in pairs],
                 pct=[_pct(v, total) or 0 for _, v in pairs], total=total, measure=measure)


@dataclass(frozen=True)
class ChartContext:
    """What every chart of one answer shares: the governed measure, whether every row came back,
    and the data's last date (``data_as_of``)."""

    measure: str | None
    whole: bool
    as_of: str | None


@dataclass(frozen=True)
class SplitColumns:
    """The three columns a split chart reads: time, label (the item) and the measure's values."""

    time: int
    label: int
    value: int


def _split(columns: list[str], rows: list[list[Any]], picked: SplitColumns,
           context: ChartContext) -> list[Any]:
    """One measure by a time column AND one label column (e.g. sales by category by year):
    a line per item when there are 3+ periods, else grouped bars per period; then the
    headline figures and each item's share over the whole span."""
    t, lab, i = picked.time, picked.label, picked.value
    measure, as_of = context.measure, context.as_of
    summable = context.whole and additive(columns[i], measure)
    times = sorted({_text(r[t]) for r in rows})
    items_total: dict[str, float] = {}
    cell: dict[tuple[str, str], Any] = {}
    for r in rows:
        k, x, v = _text(r[lab]), _text(r[t]), r[i]
        cell[(k, x)] = v
        if _is_num(v):
            items_total[k] = items_total.get(k, 0) + v
    names = sorted(items_total, key=lambda k: -items_total[k])
    name = measure or human(columns[i])
    cat, tname = human(columns[lab]), human(columns[t])
    out: list[Any] = []
    if summable and len(times) >= 2:
        per_time = [_sum([cell.get((k, x)) for k in names]) for x in times]
        ks = kpis_for_series(times, per_time, measure, True, as_of)
        if ks:
            top, top_v = names[0], _round(items_total[names[0]])
            share = _pct(top_v, sum(per_time))
            ks.items = [k for k in ks.items if k.label != "Peak"] + [
                Kpi(label=f"Top {cat.lower()}", value=top,
                    note=f"{share}% of the total" if share is not None else None)]
            out.append(ks)
    if len(names) <= MAX_SERIES and len(times) >= 3:
        part = partial_periods(times, as_of)
        out.append(Line(title=f"{name} by {tname} and {cat}", x_label=tname, x=times,
                        measure=measure, partial_periods=part, data_to=as_of if part else None,
                        series=[Series(name=k, values=[_num_or_none(cell.get((k, x)))
                                                       for x in times]) for k in names]))
    elif len(names) <= MAX_BARS and len(times) <= MAX_SERIES:
        out.append(Bars(title=f"{name} by {cat} and {tname}", category=cat, labels=names,
                        series=[Series(name=x, values=[_num_or_none(cell.get((k, x)))
                                                       for k in names]) for x in times],
                        measure=measure))
    if summable:
        sh = share_block(f"Share of {name} by {cat}", names,
                         [_round(items_total[k]) for k in names], measure)
        if sh:
            out.append(sh)
    return out


def _plain_measures(columns: list[str], nums: list[int]) -> list[int]:
    """The number columns that are not percentages; all of them when every one is."""
    return [i for i in nums if not _PCT.search(columns[i])] or nums


def _tile(body: dict[str, Any], columns: list[str], row: list[Any], kinds: dict[str, list[int]],
          measure: str | None) -> Tile:
    """One number in one row: a tile named by the row's labels and times."""
    i = kinds["num"][0]
    names = [_text(row[j]) for j in sorted(kinds["label"] + kinds["time"])]
    note = _range_label(body.get("time_range"))
    return Tile(label=", ".join(names) or measure or human(columns[i]), value=row[i],
                measure=measure or human(columns[i]), note=note)


def _time_lines(columns: list[str], rows: list[list[Any]], t: int, plain: list[int],
                context: ChartContext) -> list[Any]:
    """Measures over one time column: a line per measure, with headline figures for a single one."""
    if any(r[t] is None for r in rows):
        return []
    measure = context.measure
    single = len(plain) == 1
    head: list[Any] = []
    if single:
        ks = kpis_for_series([_text(r[t]) for r in rows], _col(rows, plain[0]), measure,
                             context.whole and additive(columns[plain[0]], measure), context.as_of)
        if ks:
            head.append(ks)
    xs = [_text(r[t]) for r in rows]
    part = partial_periods(xs, context.as_of)
    if single:
        title = f"{measure or human(columns[plain[0]])} by {human(columns[t])}"
    else:
        title = f"By {human(columns[t])}"
    return head + [Line(title=title,
                        x_label=human(columns[t]), x=xs, measure=measure, partial_periods=part,
                        data_to=context.as_of if part else None,
                        series=[Series(name=(measure or human(columns[i])) if single
                                       else human(columns[i]),
                                       values=[_num_or_none(v) for v in _col(rows, i)])
                                for i in plain])]


def _label_bars(columns: list[str], rows: list[list[Any]], lab: int, i: int,
                context: ChartContext) -> list[Any]:
    """One measure by one label column: bars largest first, with headline figures and shares."""
    measure = context.measure
    if all(_is_num(r[i]) for r in rows):     # largest first; the table keeps the query's order
        rows = sorted(rows, key=lambda r: -r[i])
    shown = rows[:MAX_BARS]
    name = measure or human(columns[i])
    cat = human(columns[lab])
    out: list[Any] = []
    all_labels, all_values = [_text(r[lab]) for r in rows], _col(rows, i)
    summable = context.whole and additive(columns[i], measure) and \
        all(_is_num(v) for v in all_values)
    if summable:
        out.append(kpis_for_items(cat, all_labels, all_values, measure))
    out.append(Bars(title=f"{name} by {cat}", category=cat,
                    labels=[_text(r[lab]) for r in shown],
                    series=[Series(name=name, values=[_num_or_none(r[i]) for r in shown])],
                    measure=measure, more=max(0, len(rows) - MAX_BARS)))
    if summable:
        sh = share_block(f"Share of {name} by {cat}", all_labels, all_values, measure)
        if sh:
            out.append(sh)
    return out


def _rows_chart(body: dict[str, Any], columns: list[str], rows: list[list[Any]],
                kinds: dict[str, list[int]], measure: str | None) -> list[Any]:
    """Two or more rows with a number: split, time-series or bar chart, by the columns' kinds."""
    nums, times, labels = kinds["num"], kinds["time"], kinds["label"]
    context = ChartContext(measure, not body.get("rows_truncated"), body.get("data_as_of"))
    varying = _varying(rows, labels)
    plain = _plain_measures(columns, nums)
    one_label_by_time = len(times) == 1 and len(varying) == 1 and len(plain) == 1
    if one_label_by_time and not any(row[times[0]] is None for row in rows):
        return _split(columns, rows, SplitColumns(times[0], varying[0], plain[0]), context)
    if len(times) == 1 and not varying:
        return _time_lines(columns, rows, times[0], plain, context)
    if not times and len(nums) == 1 and len(labels) == 1:
        return _label_bars(columns, rows, labels[0], nums[0], context)
    return []


def _chart(body: dict[str, Any]) -> list[Any]:
    """The figure blocks for the rows, by the shape of the result (ADR-0031): at most one
    chart (or tile), with ``Kpis`` before it and a ``Share`` after it where the measure is
    additive and every row was returned."""
    columns, rows = list(body.get("columns") or []), list(body.get("rows") or [])
    if not columns or not rows:
        return []
    measure = _measure(body)
    if body.get("compare"):
        return _compare_chart(body, columns, rows, measure)
    if body.get("route") == "forecast":
        fc = _forecast_chart(body, columns, rows, measure)
        if fc is not None:
            return fc
    if body.get("route") == "graph":
        return _names(columns, rows, bool(body.get("rows_truncated")))
    kinds = _classify(columns, rows)
    if len(rows) == 1 and len(kinds["num"]) == 1:
        return [_tile(body, columns, rows[0], kinds, measure)]
    if len(rows) < 2 or not kinds["num"]:
        return []
    return _rows_chart(body, columns, rows, kinds, measure)


def _queries(body: dict[str, Any]) -> list[str]:
    out = [body["sql"]] if body.get("sql") else []
    second = (body.get("compare") or {}).get("second_sql")
    if second:
        out.append(second)
    if body.get("cypher"):
        out.append(body["cypher"])
    return out


def _check(body: dict[str, Any]) -> Check | None:
    c = body.get("check")
    if not isinstance(c, dict) or not isinstance(c.get("ok"), bool):
        return None
    kw: dict[str, Any] = {"ok": c["ok"]}
    if isinstance(c.get("numbers_checked"), int):
        kw["numbers_checked"] = c["numbers_checked"]
    if isinstance(c.get("unsupported"), list):
        kw["unsupported"] = [str(u) for u in c["unsupported"]]
    return Check(**kw)


def _working(body: dict[str, Any]) -> Working:
    understood = [UnderstoodLine(words=str(u.get("words") or ""), meaning=str(u.get("meaning") or ""),
                                 detail=str(u.get("detail") or ""), source=str(u.get("source") or ""))
                  for u in body.get("understood") or [] if isinstance(u, dict)]
    return Working(route=str(body.get("route") or "none"), understood=understood,
                   assumptions=[str(a) for a in body.get("assumptions") or []],
                   queries=_queries(body), tables=[str(t) for t in body.get("tables") or []],
                   tool=body.get("tool") or None, check=_check(body),
                   data_as_of=body.get("data_as_of"), model=body.get("model"),
                   cost_usd=_num_or_none(body.get("cost_usd")),
                   latency_ms=_num_or_none(body.get("latency_ms")))


def _choices(options: list[Any]) -> list[Choice]:
    out = []
    for o in options or []:
        if not isinstance(o, dict) or not o.get("label"):
            continue
        out.append(Choice(label=str(o["label"]),
                          question=str(o["rephrase"]) if o.get("rephrase") else None,
                          metric=str(o["metric"]) if o.get("metric") else None))
    return out


WRITTEN_BY: dict[str, Literal["model", "code", "quote"]] = {
    "model": "model", "template": "code", "quote": "quote",
    "code": "code"}          # an investigation's code lines, after the model's summary failed


def _summary(text: str, answer_mode: Any, check: Check | None) -> Summary:
    """``Summary``'s three fields from the answer's ``answer_mode`` and ``check`` (see its
    docstring). The answer's ``check`` belongs to the model's last sentence; it describes the
    shown text only when the model wrote that text."""
    by = WRITTEN_BY.get(str(answer_mode)) if answer_mode else None
    if by in ("code", "quote"):
        return Summary(text=text, checked=None, written_by=by, model_text_rejected=check is not None)
    return Summary(text=text, checked=check.ok if check else None, written_by=by)


def blocks_from_answer(body: dict[str, Any], *, thread: str | None = None) -> AnswerState:
    """The blocks for one answer body, in order (ADR-0031, "Chart rules"):

    * not answered: a ``Question`` for a clarifying question; else a ``Notice`` (refused,
      unavailable, limit, or error), then a ``Question`` with the body's other ways to ask;
      ``Working`` when there is anything to show;
    * answered: ``Summary``, then at most one chart (``Tile``, ``Bars``, ``Line`` or ``Band``,
      by the result's shape), the ``Table`` whenever there are rows, ``Sources`` when documents
      were cited, and ``Working`` last;
    * an investigation (the body carries ``investigation``): ``Summary``, ``DataNotes``,
      ``Plan``, one ``Finding`` per finding, a ``Notice`` (limit) naming what did not finish,
      and ``Working`` (see ``_investigation_answer``);
    * every answer whose body carries ``trace`` ends with a ``Trace`` (ADR-0037).
    """
    state = _answer_blocks(body, thread)
    if (tr := _trace(body.get("trace"))) is not None:
        state.blocks.append(tr)
    return state


def _trace(dump: Any) -> Trace | None:
    """The body's ``trace`` as a block, or None (absent or malformed: never fails the answer)."""
    if not isinstance(dump, dict):
        return None
    from pydantic import ValidationError
    try:
        return Trace.model_validate({**dump, "type": "trace"})
    except ValidationError:
        return None


def _answer_blocks(body: dict[str, Any], thread: str | None) -> AnswerState:
    status = str(body.get("status") or "error")
    text = str(body.get("text") or "")
    blocks: list[Any] = []
    working = _working(body)
    inv = _investigation(body.get("investigation")) if status == "answered" else None
    if inv is not None:
        return _investigation_answer(body, inv, text, working, thread)
    if status != "answered":
        choices = _choices(body.get("options") or [])
        if status == "clarify":
            blocks.append(Question(text=text, choices=choices))
        else:
            blocks.append(Notice(kind=NOTICE_KIND.get(status, "error"), text=text))
            if choices:
                blocks.append(Question(text=CHOICES_AFTER.get(status, "You could ask instead:"),
                                       choices=choices))
        if (working.understood or working.assumptions or working.queries or working.tables
                or working.tool or working.check):
            blocks.append(working)
    else:
        summary = _summary(text, body.get("answer_mode"), working.check)
        if working.check is not None and summary.written_by is not None:
            working.check.used = summary.written_by == "model"
        blocks.append(summary)
        blocks += _chart(body)
        if body.get("columns") and body.get("rows"):
            blocks.append(Table(columns=list(body["columns"]), rows=list(body["rows"]),
                                truncated=bool(body.get("rows_truncated"))))
        cites = [c for c in body.get("citations") or [] if isinstance(c, dict) and c.get("id")]
        if cites:
            blocks.append(Sources(items=[Source(id=str(c["id"]), title=str(c.get("title") or c["id"]))
                                         for c in cites]))
        blocks.append(working)
    return AnswerState(status=status, question=str(body.get("question") or ""),
                       thread=thread, blocks=blocks)


# --- investigations ------------------------------------------------------------------------------

UNFINISHED = "Not finished, so not in the answer: "


def _investigation(dump: Any) -> Any:
    """The body's ``investigation`` as a ``WireInvestigation``, or None (absent or malformed:
    the answer is then drawn as any other answer, never failed for its progress shape)."""
    if not isinstance(dump, dict):
        return None
    from pydantic import ValidationError

    from agentic_reporting.agents.investigation.wire import WireInvestigation
    try:
        return WireInvestigation.model_validate(dump)
    except ValidationError:
        return None


def _plan(inv: Any) -> Plan:
    return Plan(status=inv.status, plan_by=inv.plan_source, plan_note=inv.plan_note, ms=inv.ms,
                understood=list(inv.understood), model_calls=inv.model_calls, cost_usd=inv.cost_usd,
                tasks=[PlanTask(id=t.id, agent=t.agent, label=t.label, ask=t.ask, round=t.round,
                                status=t.status, steps=list(t.steps), ms=t.ms, note=t.note)
                       for t in inv.tasks])


def _findings(inv: Any) -> list[Finding]:
    from agentic_reporting.agents.investigation.wire import AGENT_LABEL
    return [Finding(task_id=f.task_id, agent=f.agent, agent_label=AGENT_LABEL.get(f.agent, f.agent),
                    title=f.title, status=f.status, lines=list(f.lines),
                    table=Table(columns=list(f.table.columns), rows=[list(r) for r in f.table.rows])
                    if f.table is not None else None,
                    sources=[Source(id=s.id, title=s.title) for s in f.sources],
                    queries=list(f.queries), checked=f.checked, note=f.note,
                    review_target=ReviewTarget(series_id=f.review_target.series_id,
                                               periods=list(f.review_target.periods))
                    if f.review_target is not None else None)
            for f in inv.findings]


def _investigation_answer(body: dict[str, Any], inv: Any, text: str, working: Working,
                          thread: str | None) -> AnswerState:
    """``Summary`` (who wrote it, checked or not, as on every route), ``DataNotes`` (the code's
    completeness verdict, above everything the agents found), ``Plan``, one ``Finding`` per
    finding, a ``Notice`` of kind ``limit`` when a cap or the deadline cut something off, and
    ``Working`` (route ``investigate``, every finding's queries, the check on the summary)."""
    summary = _summary(text, body.get("answer_mode"), working.check)
    if working.check is not None and summary.written_by is not None:
        working.check.used = summary.written_by == "model"
    queries: list[str] = []
    for q in [*working.queries, *(q for f in inv.findings for q in f.queries)]:
        if q and q not in queries:
            queries.append(q)
    working.queries = queries
    working.route = str(body.get("route") or "investigate")
    blocks: list[Any] = [summary]
    if inv.data_notes:
        blocks.append(DataNotes(items=list(inv.data_notes)))
    blocks.append(_plan(inv))
    blocks += _findings(inv)
    if inv.unfinished:
        blocks.append(Notice(kind="limit", text=UNFINISHED + "; ".join(inv.unfinished) + "."))
    blocks.append(working)
    return AnswerState(status=str(body.get("status") or "answered"),
                       question=str(body.get("question") or inv.question), thread=thread,
                       blocks=blocks)


def blocks_from_investigation(dump: dict[str, Any], question: str | None = None,
                              thread: str | None = None) -> AnswerState:
    """A progress snapshot while an investigation runs (status ``working``): the ``Plan`` and
    the findings so far, nothing else. No summary and no data notes: nothing is drawn before
    the checker passed it except the plan and the code-written findings (each finding reaches
    the wire only after the code checker read it). Raises on a malformed dump; the stream
    skips that snapshot."""
    from agentic_reporting.agents.investigation.wire import WireInvestigation
    inv = WireInvestigation.model_validate(dump)
    return AnswerState(status="working", question=question or inv.question, thread=thread,
                       blocks=[_plan(inv), *_findings(inv)])


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["--schema"]:
        print(json.dumps(schema(), indent=2, sort_keys=True))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
