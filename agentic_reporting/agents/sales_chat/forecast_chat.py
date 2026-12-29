"""Forecast questions in the chatbot: a model picks the MCP tool, code checks the pick.

    "What demand do we expect for Bikes in Germany next quarter?"

The rule of this route: **the model chooses the tool and the slots; code supplies and
verifies every value** (ADR-0018). It mirrors the SQL route, where the model writes SQL and
code resolves the filters and dates first and checks they are in the SQL.

1. **Is it a forecast question?** A word list, no model (``is_forecast_question``). A
   forecast-worded question never goes to the SQL route, so it is never answered from history.
2. **Understand, in code.** Names come from the value index. Forecasts exist by product
   category and sales territory region only; any other name (a subcategory, a model, a
   country) is refused, with its parent category or region offered when the hierarchy has
   exactly one. The unit is units sold; a money word ("sales") is refused with a "units"
   rephrase. Words nobody understood stop the run, as on the SQL route. Time words become a
   horizon ("next quarter" = 3 months) or months (YYYY-MM), counted from the last month the
   model saw (read from the store, not from today).
3. **The model picks** one tool from the server's own list (``forecasting.client.list_tools``)
   and fills its arguments from the RESOLVED block. Code first narrows the list to the tools
   that fit what was named and what the question asks for (``offered_tools``: "why" → the
   explain tool, "which series" → the listing, an accuracy word → the backtest report).
4. **Code checks the pick** (``check_pick``): a listed tool, arguments that fit its schema,
   every value one code resolved, nothing resolved left out. One repair turn, then refuse.
   First, arguments code did not resolve and the tool does not require are dropped and
   recorded (``drop_unasked``): code owns the arguments, the model only picks the tool.
5. **Call the tool over MCP.** A status other than ``ok`` is a plain refusal.
6. **Answer.** A table of one of the five known tools: code writes the sentence, each number
   next to what its row and column say it is (``tool_sentence``; 8 Dec 2026). Any other table
   (a tool the chat has not seen): one row is a template sentence; more rows, the model writes
   one or two sentences, checked by the number checker and a hedge rule; one repair; else
   template lines.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from agentic_reporting.agents.report.draft import SectionDraft
from agentic_reporting.agents.report.draft import user_message as draft_message
from agentic_reporting.agents.report.skill_checks import has_word
from agentic_reporting.agents.sales_chat.chat import (
    ChatAnswer,
    Warehouse,
    _fmt,
    _time_words,
    _without_spans,
    not_understood,
)
from agentic_reporting.agents.sales_chat.timeframe import NUM_WORDS, resolve
from agentic_reporting.core import progress
from agentic_reporting.core.check import RowText, check_section, row_labels
from agentic_reporting.core.prompt_guard import safe_error
from agentic_reporting.core.providers.base import ProviderUnavailable, ToolChoice, pick_tool
from agentic_reporting.data.query import QueryResult, is_number, table_result
from agentic_reporting.data.schema_graph import link, stem, tokens

# --- step 1: is it a forecast question? -------------------------------------------------------

_N = r"(\d{1,2}|" + "|".join(NUM_WORDS) + r")"
NEXT_RE = re.compile(rf"\bnext\s+(?:{_N}\s+)?(month|quarter|year)s?\b", re.I)
ROUTE_RE = re.compile(r"\b(?:forecast\w*|predict\w*|projection\w*|projected|expect\w*|outlook"
                      r"|backtest\w*)\b", re.I)


def is_forecast_question(question: str) -> bool:
    """Forecast words (forecast, predicted, projection, projected, expect(ed), outlook,
    backtest) or a future time phrase ("next month", "next quarter", "next 2 months",
    "next year"). Whole words, any case. No model.

    "Demand" alone does not route here: "demand for Bikes last month" is about the past, and
    is answered from the warehouse as units sold (``demand`` is a synonym of ``total_units``)."""
    return bool(ROUTE_RE.search(question) or NEXT_RE.search(question))


# --- the route's configuration --------------------------------------------------------------

@dataclass
class Forecasts:
    """Where the forecasts are and who picks the tool. ``store=None``: the client's default
    (``FORECAST_STORE``, else ``forecasting/out/forecast_store.sqlite``)."""
    store: str | None
    picker: Any
    transport: str = "inprocess"


NOT_SET_UP = ("Forecasts are not set up here, so I cannot answer a forecast question. I will "
              "not answer it from past sales instead: history is not a forecast.")
CATEGORY = "DimProductCategory.EnglishProductCategoryName"
TERRITORY = "DimSalesTerritory.SalesTerritoryRegion"
KEYS = {CATEGORY: "category", TERRITORY: "territory"}     # the two names a series is keyed by
UNIT_METRIC = "total_units"
TIME_KEYS = ("horizon_months", "period", "from_period", "to_period")
INFERRED = {"level"}           # worked out by code, not named by the user
# Words this route understands besides names and time phrases (so they are not "unknown").
VOCAB = set(tokens(
    "forecast forecasts forecasted forecasting predict predicted prediction predictions "
    "projection projections projected expect expected expecting outlook demand next upcoming "
    "coming ahead accuracy accurate error errors good well explain explained why driver "
    "drivers series actual actuals backtest you sell sold selling be will going"))


# --- step 2: understand, in code ------------------------------------------------------------

@dataclass
class Understood:
    resolved: dict[str, Any]           # tool-argument names → values code found
    notes: list[str]                   # how each name was read, for the assumptions
    rest: str                          # the question's words without the names
    names: list[Any] = field(default_factory=list)   # the value matches behind ``resolved``


def understand(question: str, g: Any, idx: Any) -> Understood | ChatAnswer:
    """Names, the unit and unknown words; a refusal or an ask-back as a ``ChatAnswer``."""
    matches = idx.match(question)
    if bad := [m for m in matches if m.column not in KEYS]:
        return refuse_names(question, bad, idx)
    found: dict[str, list[Any]] = {}
    for m in matches:
        found.setdefault(KEYS[m.column], []).append(m)
    if any(len({m.value for m in ms}) > 1 for ms in found.values()):
        return ChatAnswer("refused", question, "Ask about one category and one territory at a "
                          "time: each forecast is one series.", route="forecast")
    rest = _without_spans(question, [(m.start, m.end) for m in matches])
    nxt = NEXT_RE.search(rest)
    explained = idx.explained(matches) | VOCAB | _time_words(rest)
    explained |= set(tokens(nxt.group(0))) if nxt else set()
    lr = link(question, g, filter_columns=[m.column for m in matches], explained_words=explained)
    if lr.clarify or (lr.metrics and lr.metrics[0] != UNIT_METRIC):
        return refuse_unit(question, lr)
    if lr.unexplained:
        out = not_understood(question, lr, idx)
        out.route = "forecast"
        return out
    cat = found["category"][0] if "category" in found else None
    ter = found["territory"][0] if "territory" in found else None
    return Understood(series_slots(cat and cat.value, ter and ter.value),
                      [name_note(m) for m in (cat, ter) if m], rest,
                      [m for m in (cat, ter) if m])


def series_slots(category: str | None, territory: str | None) -> dict[str, Any]:
    """The level that fits the names, the names, and the series id when one exists.
    A territory alone has no series of its own (``contracts.series_id`` refuses it)."""
    from forecasting.contracts import series_id
    level = "category_territory" if territory else "category" if category else "total"
    out: dict[str, Any] = {"level": level}
    if category:
        out["category"] = category
    if territory:
        out["territory"] = territory
    if category or not territory:
        out["series_id"] = series_id(category, territory)
    return out


def name_note(m: Any) -> str:
    note = f"'{m.phrase}' read as {m.label} = {m.value!r}"
    return note + "".join(f" (the same words are also a {a})" for a in m.alternatives)


def refuse_names(question: str, bad: list[Any], idx: Any) -> ChatAnswer:
    """Names that are not a category or a region: refuse, naming each one. The rephrase swaps
    EVERY such name for its parent, and is offered only when each has exactly one: a rephrase
    that fixes one name and keeps another would only be refused again."""
    them = "it" if len(bad) == 1 else "them"
    text = ("Forecasts exist by product category and by sales territory region only. "
            + _and([f"{m.value} is a {m.label}" for m in bad]) + f", so there is no forecast "
            f"for {them}.")
    parents = [parent_key(idx, m.column, m.value) for m in bad]
    for m, parent in zip(bad, parents, strict=True):
        if parent:
            text += f" {m.value} belongs to the {idx.label(parent[0])} {parent[1]}."
    if not all(parents):
        return ChatAnswer("refused", question, text, route="forecast")
    rephrase = question
    for m, (_, value) in zip(bad, parents, strict=True):
        rephrase = swap_phrase(rephrase, m.phrase, value)
    label = " · ".join(f"{value} ({idx.label(col)})" for col, value in parents)
    return ChatAnswer("refused", question, text, route="forecast",
                      options=[{"label": label, "rephrase": rephrase}])


def _and(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def parent_key(idx: Any, column: str, value: str, hops: int = 3) -> tuple[str, str] | None:
    """Walk up the value hierarchy the value index already holds (``belongs_to`` pairs, read
    from foreign keys) to a category or a region. Only one parent counts; several is no offer."""
    frontier = {(column, value)}
    for _ in range(hops):
        frontier = {(b, y) for (a, b), rows in idx.pairs.items() for c, v in frontier
                    if a == c for x, y in rows if x == v}
        hits = {(c, v) for c, v in frontier if c in KEYS}
        if hits or not frontier:
            return hits.pop() if len(hits) == 1 else None
    return None


def swap_phrase(question: str, phrase: str, new: str) -> str:
    """Replace the user's words for ``phrase`` ("mountain bikes") with ``new``, any case."""
    pattern = r"\W+".join(re.escape(w) for w in phrase.split())
    return re.sub(rf"(?<!\w){pattern}(?!\w)", new, question, count=1, flags=re.I)


def refuse_unit(question: str, lr: Any) -> ChatAnswer:
    """The forecasts are units sold; a money or channel word is refused, with a rephrase."""
    if lr.clarify:
        label, words = lr.clarify["phrase"], set(tokens(lr.clarify["phrase"]))
    else:
        d = lr.metric_definitions[lr.metrics[0]]
        label = d["label"]
        words = set(tokens(lr.evidence.get(f"metric:{lr.metrics[0]}", "").removeprefix("matched ")))
    text = (f"Forecasts are in units sold (internet and reseller orders together), not "
            f"{label}. I will not turn a units forecast into another measure.")
    rephrase = swap_words(question, words, "units")
    options = [{"label": "units sold", "rephrase": rephrase}] if rephrase != question else []
    return ChatAnswer("refused", question, text, options=options, route="forecast")


def swap_words(question: str, stems: set[str], new: str) -> str:
    """Replace the first run of words whose stem is in ``stems`` ("gross margin") with ``new``."""
    hits = [m for m in re.finditer(r"[A-Za-z]+", question) if stem(m.group(0).lower()) in stems]
    if not hits:
        return question
    end = hits[0].end()
    for m in hits[1:]:
        if question[end:m.start()].strip():
            break
        end = m.end()
    return question[:hits[0].start()] + new + question[end:]


# --- time: a horizon or months, counted from the last month the model saw ------------------

def add_months(month: str, n: int) -> str:
    y, m = divmod(int(month[:4]) * 12 + int(month[5:7]) - 1 + n, 12)
    return f"{y:04d}-{m + 1:02d}"


def time_slots(rest: str, anchor: str) -> tuple[dict[str, Any], str | None]:
    """``next quarter`` → horizon 3; ``next month`` → horizon 1 and that month; a past or
    named period ("last month", "Q4 2013", "January 2014") → from/to months. ``anchor`` is
    the store's ``trained_through`` month: "next month" is the month after it."""
    if m := NEXT_RE.search(rest):
        n = (int(m.group(1)) if (m.group(1) or "").isdigit() else NUM_WORDS.get(m.group(1), 1)
             ) * {"month": 1, "quarter": 3, "year": 12}[m.group(2).lower()]
        first, last = add_months(anchor, 1), add_months(anchor, n)
        slots: dict[str, Any] = {"horizon_months": n, **({"period": first} if n == 1 else {})}
        span = first if n == 1 else f"{first} to {last}"
        return slots, (f"'{m.group(0)}' read as {n} month(s) after {anchor}, the last month "
                       f"the model saw: {span}")
    y, mo = int(anchor[:4]), int(anchor[5:7])
    end = date(y + mo // 12, mo % 12 + 1, 1).toordinal() - 1      # last day of the anchor month
    tr = resolve(rest, date.fromordinal(end))
    if not tr:
        return {}, None
    first, last = tr.start[:7], tr.end[:7]
    slots = {"from_period": first, "to_period": last, **({"period": first} if first == last
                                                          else {})}
    return slots, (f"'{tr.phrase}' read as {first}" + (f" to {last}" if last != first else "")
                   + f" ({tr.rule}; relative words count back from {anchor})")


# --- steps 3 and 4: the model picks, code checks ------------------------------------------

QUESTION_MARKER = "QUESTION:"
RESOLVED_MARKER = "RESOLVED_JSON:"
PICK_MAX_TOKENS = 300
PICK_SYSTEM = """You choose one forecast tool to answer a business question, and its arguments.

Rules, in order of importance:
1. Choose exactly one tool from the tool list. Use its name exactly as listed.
2. Take every argument value from the RESOLVED block, exactly as written. Never invent,
   respell or change a value. RESOLVED uses the tools' own argument names.
3. Pass every RESOLVED value that the chosen tool can take. You may leave one out only if
   the tool's default is the same value.
4. Leave out every argument that RESOLVED does not give: the tool's default then applies.
5. If the question names a place or a period the tool cannot take, choose a tool that can.

In RESOLVED: level, category, territory and series_id name the forecast series;
horizon_months is how many months ahead; period is one month (YYYY-MM); from_period and
to_period are a range of past months."""


def pick_message(question: str, resolved: dict[str, Any], problems: list[str] | None = None,
                 previous: dict[str, Any] | None = None) -> str:
    parts = [QUESTION_MARKER, question, "", RESOLVED_MARKER, json.dumps(resolved, sort_keys=True)]
    if problems:
        parts += ["", "REPAIR: your previous choice was rejected by the code check.",
                  f"Previous choice: {json.dumps(previous, sort_keys=True)}",
                  "Problems: " + " ".join(problems), "Choose again, following the rules."]
    return "\n".join(parts)


def check_pick(tool: str | None, args: dict[str, Any], tools: list[dict[str, Any]],
               resolved: dict[str, Any]) -> list[str]:
    """Every reason the pick is not safe to call, as plain sentences. Pure: no MCP, no model.

    The tool must be listed; the arguments must fit its JSON schema; every argument must be
    a value code resolved (or the tool's own default); nothing resolved may be dropped."""
    listed = {t["name"]: t for t in tools}
    if tool not in listed:
        return [f"'{tool}' is not a tool the forecast server offers for this question "
                f"({', '.join(listed)})."]
    schema = listed[tool]["input_schema"]
    props = schema.get("properties", {})
    problems = schema_problems(args, schema)
    for k, v in args.items():
        if k in resolved and v != resolved[k]:
            problems.append(f"{k} is {v!r}, but the question gives {resolved[k]!r}.")
        elif k not in resolved and v != props.get(k, {}).get("default"):
            problems.append(f"{k} is {v!r}, but the question gives no {k}; leave it out.")
    for k, v in resolved.items():
        default = props.get(k, {}).get("default")
        if k in props and k not in args and default != v and not (k in INFERRED and default is None):
            problems.append(f"{k} {v!r} was left out, so the tool would use {default!r} instead.")
    for what, carriers in carriers_of(resolved).items():
        if not set(carriers) & set(props):
            problems.append(f"{tool} cannot take {what}; its answer would be about more than "
                            "was asked.")
    return problems


def drop_unasked(tool: str | None, args: dict[str, Any], tools: list[dict[str, Any]],
                 resolved: dict[str, Any], keep: frozenset[str] = frozenset()
                 ) -> tuple[dict[str, Any], dict[str, Any]]:
    """Code owns the arguments; the model only picks the tool. Split the model's arguments
    into those the check will judge and those dropped before it (name → the model's value).

    Dropped: an argument code did not resolve, that the tool's schema does not require, and
    that is not in ``keep``; and an inferred ``level`` for a tool whose level defaults to null
    (a listing). Pure: no MCP, no model. An unlisted tool keeps everything (the check refuses
    it anyway).

    Found on 8 Dec 2026, live on dev and prod: Gemma 3 12B fills optional arguments the
    question never gave (``territory: "All Regions"``, ``to_period: "2024-03"``), repeats it
    in the repair turn, and plain questions were refused."""
    # Why dropping cannot change what is asked: every name or time the user gave is either
    # resolved by code or stops the run before the pick (an unknown word is not_understood; a
    # subcategory, country or money word is refused). So an unresolved argument is never the
    # user's; it is the model's guess. Dropping it leaves exactly the call a faithful pick
    # makes (rule 4 of PICK_SYSTEM: the tool's default applies), which the check already
    # accepts. Resolved values are never dropped: a wrong one, or one left out, still goes to
    # repair and then refusal, and so does a required argument code did not resolve. The one
    # gap: time words code understood but did not turn into months ("year over year"). There
    # the model's period may be the user's, so the caller keeps the time keys and the check
    # refuses them as before.
    # Not covered (no code rule exists for it): the model's choice of tool. A wrong tool whose
    # invented arguments used to get it refused by accident is now called with the resolved
    # values; it can still only carry what was asked (``carriers_of``).
    #
    # An inferred value (``level``: code works it out from which names were given, the user
    # never says it) picks a series. A tool whose argument defaults to null lists ("all
    # levels"): there the user named no level, so the inferred one is dropped too. Without
    # this, "How accurate is the forecast?" showed the total series only (8 Dec 2026).
    listed = {t["name"]: t for t in tools}
    if tool not in listed:
        return dict(args), {}
    schema = listed[tool]["input_schema"]
    required, props = set(schema.get("required", [])), schema.get("properties", {})

    def asked(k: str) -> bool:
        if k in required or k in keep:
            return True
        if k in INFERRED and k in props and props[k].get("default") is None:
            return False
        return k in resolved
    kept = {k: v for k, v in args.items() if asked(k)}
    return kept, {k: v for k, v in args.items() if k not in kept}


def schema_problems(args: dict[str, Any], schema: dict[str, Any]) -> list[str]:
    """The arguments against the tool's own JSON schema (as the server lists it)."""
    from jsonschema import Draft202012Validator
    return [f"arguments: {e.message}." for e in Draft202012Validator(schema).iter_errors(args)]


def fitting_tools(tools: list[dict[str, Any]], resolved: dict[str, Any]) -> list[dict[str, Any]]:
    """The tools that could answer this question: each can take everything the user named,
    and needs nothing the question does not give. The model then picks among these only.

    Found on 5 Dec 2026, live on AWS: for "Bikes in Germany next quarter" Gemma 3 12B chose
    forecast_vs_actual (a tool about past months) and invented a month, twice. The check
    refused, correctly, but the user got no answer. Code already knows which tools cannot
    fit, so it does not offer them. If none fit, the full list goes on and the check refuses."""
    return [t for t in tools if fits(t, resolved)] or tools


def fits(tool: dict[str, Any], resolved: dict[str, Any]) -> bool:
    """The tool can take everything the user named and needs nothing the question lacks."""
    schema = tool["input_schema"]
    props = schema.get("properties", {})
    needs = [k for k in schema.get("required", []) if k not in resolved]
    return not needs and all(set(c) & set(props) for c in carriers_of(resolved).values())


# What the question asks for, by its words, and the tools that answer that, in order of
# preference. Found on 8 Dec 2026, live: Gemma 3 12B answered "Which series can you
# forecast?" with forecast_vs_actual and "Why is the Bikes forecast ...?" with get_forecast.
# Each tool's own description says what it is for (forecasting/mcp_server.DESCRIPTIONS);
# these words are the questions those descriptions answer. First matching rule wins.
INTENTS: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    (("forecast vs actual", "forecast versus actual", "forecasts vs actuals", "against actual",
      "against actuals", "how did the forecast do"), ("forecast_vs_actual",)),
    (("why", "explain", "explained", "driver", "drivers"), ("explain_forecast",)),
    (("accuracy", "accurate", "error", "errors", "backtest", "how good", "how well"),
     ("backtest_report", "forecast_vs_actual")),     # a named series: its months vs actuals
    (("which series", "what series", "what can you forecast", "what do you forecast"),
     ("list_series",)),
]


LOOSE = {"how good", "how well"}      # accuracy words only when no future months are named


def offered_tools(rest: str, tools: list[dict[str, Any]], resolved: dict[str, Any]
                  ) -> list[dict[str, Any]]:
    """The tools the model may pick from. Pure: no MCP, no model.

    ``rest`` is the question without its names. When an intent rule matches, only its first
    listed tool that fits is offered; if none of its tools fits, they are all offered and the
    check refuses (a refusal, never another tool's answer to a different question). No intent
    word, or none of the rule's tools listed by the server: ``fitting_tools``, as before."""
    from agentic_reporting.agents.report.skill_checks import has_word
    listed = {t["name"]: t for t in tools}
    # "How well will Bikes sell next quarter?" asks for a forecast, not for its accuracy: the
    # two loose accuracy phrases do not count when the question names months ahead.
    ahead = "horizon_months" in resolved
    for words, names in INTENTS:
        if any(has_word(rest, w) for w in words if not (ahead and w in LOOSE)):
            mine = [listed[n] for n in names if n in listed]
            if not mine:
                break
            return next(([t] for t in mine if fits(t, resolved)), mine)
    return fitting_tools(tools, resolved)


def carriers_of(resolved: dict[str, Any]) -> dict[str, list[str]]:
    """Each thing the user named, and the resolved arguments that can carry it."""
    out = {}
    ids = ["series_id"] if "series_id" in resolved else []
    for key in ("category", "territory"):
        if key in resolved:
            out[f"the {key} {resolved[key]!r}"] = [key, *ids]
    times = [k for k in TIME_KEYS if k in resolved]
    if times:
        out["the period asked for"] = times
    return out


def pick_checked(question: str, resolved: dict[str, Any], tools: list[dict[str, Any]],
                 picker: Any, keep: frozenset[str] = frozenset()
                 ) -> tuple[ToolChoice, list[str], bool, list[int | float], dict[str, Any]]:
    """One pick, checked; one repair turn naming what was wrong. Returns the last choice
    (its arguments after ``drop_unasked``: what would be sent), its problems (empty = safe),
    whether a repair was needed, the usage spent, and what was dropped from that choice."""
    problems: list[str] = []
    previous: dict[str, Any] | None = None
    spent: list[int | float] = [0, 0, 0.0]
    for attempt in range(2):
        msg = pick_message(question, resolved, problems or None, previous)
        with progress.stage("pick_tool"):
            choice = pick_tool(picker, system=PICK_SYSTEM, max_tokens=PICK_MAX_TOKENS,
                               messages=[{"role": "user", "content": msg}], tools=tools)
        spent = [spent[0] + choice.input_tokens, spent[1] + choice.output_tokens,
                 spent[2] + choice.cost_usd]
        with progress.stage("check_pick"):
            args, dropped = drop_unasked(choice.tool, choice.arguments, tools, resolved, keep)
            choice = choice.model_copy(update={"arguments": args})
            problems = check_pick(choice.tool, args, tools, resolved)
        if not problems:
            return choice, [], attempt == 1, spent, dropped
        previous = {"tool": choice.tool, "arguments": args}
    return choice, problems, True, spent, dropped


# --- step 5: the MCP calls ------------------------------------------------------------------

def list_tools(fc: Forecasts) -> list[dict[str, Any]]:
    from forecasting.client import list_tools as listed
    return listed(store=fc.store, transport=fc.transport)


def call(fc: Forecasts, name: str, args: dict[str, Any]) -> dict[str, Any]:
    from forecasting.client import call_tool
    return call_tool(name, args, store=fc.store, transport=fc.transport)


def store_meta(fc: Forecasts) -> dict[str, Any]:
    """The store's provenance (run, model, trained through): every tool returns it; the
    smallest call is the one total series."""
    return call(fc, "list_series", {"level": "total"})["meta"]


# --- the route ------------------------------------------------------------------------------

FORECAST_LINE = {"words": "forecast", "meaning": "Units sold, forecast",
                 "detail": "Internet and reseller orders together: the governed metric "
                           f"{UNIT_METRIC}, forecast by month.", "source": "governed metric"}


def read_as(got: Understood, time_note: str | None, idx: Any, db: Any) -> list[dict[str, str]]:
    """The "Understood as" lines of a forecast question (``understood``)."""
    from agentic_reporting.agents.sales_chat.understood import entity_line, note_line, safe_hierarchy
    h = safe_hierarchy(db, idx)
    return [FORECAST_LINE, *(entity_line(m, h) for m in got.names), *note_line(time_note)]


@dataclass(frozen=True)
class CheckedCall:
    """A tool call code has checked: the model's pick, the arguments code resolved from the
    question, and the notes on how its time words were read."""
    choice: ToolChoice
    resolved: dict[str, Any]
    notes: list[str]


def forecast_answer(question: str, warehouse: Warehouse, fc: Forecasts | None,
                    answer_provider: Any) -> ChatAnswer:
    """A forecast question answered from the forecast store through a checked tool call."""
    if fc is None:
        return ChatAnswer("unavailable", question, NOT_SET_UP, route="forecast")
    idx, db = warehouse.index, warehouse.db
    with progress.stage("understand"):
        got = understand(question, warehouse.schema, idx)
    if isinstance(got, ChatAnswer):
        return got
    try:
        with progress.stage("list_tools"):
            tools, meta = list_tools(fc), store_meta(fc)
    except (ImportError, RuntimeError, OSError) as e:
        return ChatAnswer("unavailable", question, f"Forecasts are not available here: {safe_error(e)}",
                          route="forecast")
    slots, time_note = time_slots(got.rest, meta["trained_through"])
    resolved = {**got.resolved, **slots}
    notes = got.notes + ([time_note] if time_note else [])
    lines = read_as(got, time_note, idx, db)
    # Time words code understood but did not turn into months: a model's period may be the
    # user's, so it is never dropped (``drop_unasked``); the check judges it.
    keep = frozenset(TIME_KEYS) if _time_words(got.rest) and not slots else frozenset()
    try:
        offered = offered_tools(got.rest, tools, resolved)
        choice, problems, repaired, spent, dropped = pick_checked(question, resolved, offered,
                                                                  fc.picker, keep)
    except (ValueError, ProviderUnavailable) as e:
        return ChatAnswer("unavailable", question, f"The tool picker is not available: {safe_error(e)}",
                          route="forecast")
    ans = ChatAnswer("refused", question, "", route="forecast", understood=lines,
                     model=f"{choice.provider}/{choice.model}", input_tokens=int(spent[0]),
                     output_tokens=int(spent[1]), cost_usd=float(spent[2]),
                     tool={"name": choice.tool, "arguments": choice.arguments, "path": choice.path,
                           "repaired": repaired, "problems": problems, "resolved": resolved,
                           "dropped": dropped, "offered": [t["name"] for t in offered]})
    if problems:
        ans.text = "I will not call a forecast tool I cannot check: " + " ".join(problems)
        if "from_period" in resolved:
            ans.text += (" Ask for future months as 'next month', 'next quarter' or 'next N "
                         "months'; past months can be compared as 'forecast vs actual'.")
        if len(offered) == 1 and (needs := [k for k in offered[0]["input_schema"].get(
                "required", []) if k not in resolved]):
            ans.text += (f" This question needs {offered[0]['name']}, which needs "
                         f"{' and '.join(needs)}; the question gives none"
                         + (", so name one month, such as 'next month'." if "period" in needs
                            else "."))
        return ans
    return run_tool(ans, fc, CheckedCall(choice, resolved, notes), answer_provider)


def run_tool(ans: ChatAnswer, fc: Forecasts, checked: CheckedCall, answer_provider: Any) -> ChatAnswer:
    """Call the checked tool; answer from its table by template, else by a checked sentence."""
    from agentic_reporting.data.forecast_source import refusal_reason
    choice, resolved, notes = checked.choice, checked.resolved, checked.notes
    try:
        with progress.stage("call_tool", tool=str(choice.tool)):
            table = call(fc, str(choice.tool), choice.arguments)
    except (RuntimeError, ValueError) as e:
        ans.status, ans.text = "unavailable", f"The forecast tool failed: {safe_error(e)}"
        return ans
    ans.forecast_meta = table["meta"]
    ans.assumptions = assumptions(table["meta"], notes, resolved)
    if table["status"] != "ok":
        ans.text = f"No forecast for this. {refusal_reason(table).rstrip('.')}."
        if table["status"] == "out_of_horizon":
            from forecasting.contracts import HORIZON
            ans.text += f" The store holds {HORIZON} months ahead of {table['meta']['trained_through']}."
        return ans
    result = table_result(table["columns"], table["rows"])
    ans.status, ans.columns, ans.rows = "answered", result.columns, result.rows
    with progress.stage("write_answer"):
        text = tool_sentence(result.columns, result.rows, resolved)
        if text is None and len(result.rows) == 1:
            text = row_sentence(result.columns, result.rows[0])
    if text is not None:
        ans.text, ans.answer_mode = text, "template"
        return ans
    write_answer(ans, result, answer_provider, resolved)
    return ans


def assumptions(meta: dict[str, Any], notes: list[str], resolved: dict[str, Any]) -> list[str]:
    from agentic_reporting.agents.report.render import forecast_line
    out = ["the forecasts are units sold, internet and reseller orders together (the governed "
           f"metric {UNIT_METRIC})",
           f"model {meta['model_name']} version {meta['model_version']}, trained on actuals "
           f"through {meta['trained_through']}",
           "p10 and p90 are the low and high ends of an 80% range: the actual month should land "
           "inside it about 8 times in 10 by design; p50 is the middle forecast. Ask 'How "
           "accurate is the forecast?' for how often the range held in backtests", *notes]
    if "series_id" not in resolved:
        out.append("a territory has no forecast of its own: each category in it is shown, and "
                   "the p10 and p90 of different categories do not add up")
    if meta.get("source") == "backtest":
        out.append("these past forecasts come from the backtest (made as if at each past "
                   "month), not from forecasts published at the time")
    return [*out, f"provenance: {forecast_line(meta)}"]


# --- step 6: the answer, checked --------------------------------------------------------------

HEDGE_ANY = ("forecast", "expected", "projected")
HEDGE_NONE = ("will",)
ANSWER_MAX_WORDS = 60
ANSWER_MAX_TOKENS = 500


def row_sentence(columns: list[str], row: list[Any]) -> str:
    """One row, no model: "Forecast for Bikes, 2013-12: p10 490, p50 570, p90 655, ..."."""
    names = list(dict.fromkeys(str(v) for v in row if isinstance(v, str)))
    nums = [f"{c.replace('_', ' ')} {_fmt(v)}" for c, v in zip(columns, row, strict=True)
            if is_number(v)]
    lead = "Forecast for " if "p50" in columns else ""
    return f"{lead}{', '.join(names)}: {', '.join(nums)}."


MAX_ITEMS = 6           # items a code-written sentence names; the rest are in the table


def tool_sentence(columns: list[str], rows: list[list[Any]], resolved: dict[str, Any]
                  ) -> str | None:
    """The answer sentence for a table of one of the five known tools, written by code: each
    number next to what its row and column say it is. None: not a known tool's table (a tool
    the chat has not seen yet), so the model writes the sentence and the checker reads it.

    Found on 8 Dec 2026, live: Gemma gave a driver's value as the forecast ("projected at
    3749.67 units due to the recent level"), read counts as names ("wape_pct of 8.1 for series
    1"), and wrote three months as alternatives. Every number was a cell, so the checker passed
    them; the sentences were still wrong. The tool's contract says what each column means, so
    code writes the sentence and the model only picks the tool."""
    from forecasting.contracts import COLUMNS
    tool = next((name for name, cols in COLUMNS.items() if cols == list(columns)), None)
    if tool == "get_forecast":
        return row_sentence(columns, rows[0]) if len(rows) == 1 else months_sentence(columns, rows)
    if tool == "explain_forecast":
        return drivers_sentence(columns, rows, resolved)
    if tool == "forecast_vs_actual":
        return versus_sentence(columns, rows)
    if tool == "backtest_report":
        return accuracy_sentence(columns, rows)
    if tool == "list_series":
        return series_sentence(columns, rows)
    return None


def _series_label(series: str | None) -> str:
    """``total`` → all products; ``Bikes|Northwest`` → Bikes in Northwest."""
    if not series or series == "total":
        return "all products"
    cat, _, ter = series.partition("|")
    return f"{cat} in {ter}" if ter else cat


def _limited(items: list[str], sep: str = ", ") -> str:
    shown = sep.join(items[:MAX_ITEMS])
    return shown + (f"{sep.strip() or ','} and the rest are in the table" if len(items) > MAX_ITEMS
                    else "")


def drivers_sentence(columns: list[str], rows: list[list[Any]], resolved: dict[str, Any]) -> str:
    """"Drivers of the Bikes forecast for 2013-12, in units: recent level 593 (up), ..." in the
    tool's order (it lists the largest first)."""
    at = {c: i for i, c in enumerate(columns)}
    month = f" for {resolved['period']}" if resolved.get("period") else ""
    items = [f"{str(r[at['driver']]).replace('_', ' ')} {_fmt(r[at['contribution_units']])}"
             f" ({r[at['direction']]})" for r in rows]
    return (f"Drivers of the {_series_label(resolved.get('series_id'))} forecast{month}, in "
            f"units: {_limited(items)}. Together they make up the middle "
            "forecast (p50).")


def versus_sentence(columns: list[str], rows: list[list[Any]]) -> str:
    """"Forecast made one month ahead (p50) against actual units, Bikes: 2013-01 forecast 520,
    actual 490; ..." """
    at = {c: i for i, c in enumerate(columns)}
    series = list(dict.fromkeys(str(r[at["series_id"]]) for r in rows))
    items = [(f"{_series_label(str(r[at['series_id']]))} " if len(series) > 1 else "")
             + f"{r[at['period']]} forecast {_fmt(r[at['forecast_p50']])}, actual "
             f"{_fmt(r[at['actual']])}" for r in rows]
    who = f", {_series_label(series[0])}" if len(series) == 1 else ""
    return (f"Forecast made one month ahead (p50) against actual units sold{who}: "
            f"{_limited(items, '; ')}. These are backtest forecasts.")


def accuracy_sentence(columns: list[str], rows: list[list[Any]]) -> str:
    """"Backtest accuracy (WAPE, lower is better) of the champion model, lightgbm_global:
    8.1% at total level, 10.4% at category level, ..." """
    at = {c: i for i, c in enumerate(columns)}
    best = [r for r in rows if r[at["is_champion"]] == "yes"] or [
        next(r for r in rows if r[at["level"]] == lv)
        for lv in dict.fromkeys(r[at["level"]] for r in rows)]
    models = list(dict.fromkeys(str(r[at["model_name"]]) for r in best))
    who = (f"the champion model, {models[0]}" if len(models) == 1
           else "each level's champion model")
    items = [(f"{r[at['model_name']]} " if len(models) > 1 else "")
             + f"{_fmt(r[at['wape_pct']])}% at {str(r[at['level']]).replace('_', ' ')} level"
             for r in best]
    return (f"Backtest accuracy (WAPE, lower is better) of {who}: {_limited(items)}. The table "
            "has every model and measure.")


def series_sentence(columns: list[str], rows: list[list[Any]]) -> str:
    """"Series with a forecast: all products, Accessories, ... Too short to forecast: ..." """
    at = {c: i for i, c in enumerate(columns)}
    groups: dict[str, list[str]] = {}
    for r in rows:
        groups.setdefault(str(r[at["status"]]), []).append(_series_label(str(r[at["series_id"]])))
    parts = [("Series with a forecast" if st == "ok" else
              "Too short to forecast" if st == "too_short" else f"Status {st}")
             + f": {_limited(names)}" for st, names in groups.items()]
    return ". ".join(parts) + "."


def months_sentence(columns: list[str], rows: list[list[Any]]) -> str:
    """Forecasts over several months (or several series), no model: each p50 tied to its
    month, in the rows' order, never a sum or an average.

        Expected units sold for Bikes (p50, the middle forecast): 570 in 2013-12, 540 in
        2014-01 and 590 in 2014-02. The table shows the low-to-high range (p10 to p90).

    Found on 8 Dec 2026, live: Gemma wrote "projected to be 17180, 19408, or 22914" for next
    quarter. Every number passed the checker, yet three months read as three alternatives.
    Code knows which number belongs to which month, so code writes this sentence."""
    at = {c: i for i, c in enumerate(columns)}

    def label(r: list[Any]) -> str:
        cat = r[at["category"]] if "category" in at else None
        ter = r[at["territory"]] if "territory" in at else None
        return f"{cat or 'all products'}{f' in {ter}' if ter else ''}"

    def joined(parts: list[str]) -> str:
        return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"

    def value(r: list[Any]) -> str:
        v = r[at["p50"]]
        return _fmt(v) if is_number(v) else "no forecast"

    series = list(dict.fromkeys(label(r) for r in rows))
    periods = list(dict.fromkeys(str(r[at["period"]]) for r in rows))
    lead = "Expected units sold"
    middle = "(p50, the middle forecast)"
    if len(series) == 1:
        body = (f"{lead} for {series[0]} {middle}: "
                + joined([f"{value(r)} in {r[at['period']]}" for r in rows]))
        mids = {r[at["p50"]] for r in rows}
        if len(rows) > 1 and len(mids) == 1 and all(is_number(m) for m in mids):
            # Bikes in Germany: 256, 256, 256 looked like a fault on the chart (9 Dec 2026).
            body += (". The middle forecast is flat: the model found no trend or season it "
                     "could rely on, so it carries one level forward; the range shows the spread")
    elif len(periods) == 1:
        body = (f"{lead} in {periods[0]} {middle}: "
                + joined([f"{label(r)} {value(r)}" for r in rows]))
    else:
        body = f"{lead} {middle}: " + "; ".join(
            f"{name}: " + joined([f"{value(r)} in {r[at['period']]}" for r in rows
                                  if label(r) == name]) for name in series)
    return body + ". The table shows the low-to-high range (p10 to p90)."


def hedge_problems(text: str, columns: list[str]) -> list[str]:
    """Numbers about the future (a ``p50`` column) must sound like a forecast, never a fact."""
    if "p50" not in columns:
        return []
    out = [] if any(has_word(text, w) for w in HEDGE_ANY) else [
        "this is a forecast; use one of the words " + ", ".join(f"'{w}'" for w in HEDGE_ANY)]
    return out + [f"this is a forecast; do not use the word '{w}'"
                  for w in HEDGE_NONE if has_word(text, w)]


def write_answer(ans: ChatAnswer, result: QueryResult, provider: Any,
                 resolved: dict[str, Any]) -> None:
    """The model writes one or two sentences; numbers and hedge checked; one repair; else
    one template line per row (first ten)."""
    section = {"heading": "Answer", "max_words": ANSWER_MAX_WORDS,
               "prompt": f"Answer this question from the forecast table: {ans.question}"}
    query = {"columns": result.columns, "rows": result.rows, "facts": result.facts,
             "truncated": result.truncated}
    # Names come from the data and the tool's contract, never from the model: text cells,
    # the resolved values, and column names (coverage_80_pct holds a digit that is no claim).
    names = [v for r in result.rows for v in r if isinstance(v, str)] + [
        v for k, v in resolved.items() if k in ("category", "territory", "series_id")]
    names += [form for c in result.columns for form in (c, c.replace("_", " "))]
    problems: list[str] | None = None
    previous = None
    for _ in range(2):
        try:
            with progress.stage("write_answer"):
                resp = provider.complete(system=ANSWER_SYSTEM, max_tokens=ANSWER_MAX_TOKENS,
                                         schema=SectionDraft, messages=[{"role": "user", "content":
                                         draft_message(section, query, problems, previous)}])
        except (ValueError, ProviderUnavailable):
            break
        ans.input_tokens += resp.input_tokens
        ans.output_tokens += resp.output_tokens
        ans.cost_usd += resp.cost_usd
        d = resp.parsed if isinstance(resp.parsed, SectionDraft) else None
        if d is None:
            break
        with progress.stage("check"):
            chk = check_section(d.text, result.facts, result.dates_ok,
                                [n.model_dump() for n in d.numbers_used],
                                RowText(row_labels(result.columns, result.rows), names))
            problems = chk.problems() + hedge_problems(d.text, result.columns)
        ans.check = chk.to_dict()
        if not problems:
            ans.text, ans.answer_mode = d.text, "model"
            return
        previous = d.text
    with progress.stage("write_answer"):
        lines = [row_sentence(result.columns, r) for r in result.rows[:10]]
        more = (f" (and {len(result.rows) - 10} more rows in the table)"
                if len(result.rows) > 10 else "")
        ans.text, ans.answer_mode = " ".join(lines) + more, "template"


ANSWER_SYSTEM = """You answer a business question in one or two plain sentences, from a table
that a forecast tool returned. The table is already checked.

Rules, in order of importance:
1. Use ONLY numbers that appear in the facts table. Never compute, add up, estimate or invent
   a number. Copy each value as given.
2. Cite every number you write in numbers_used, as {"value": <number>, "fact_key": "<key>"},
   using the exact key from the facts table.
3. A forecast is not a fact. Say "forecast", "expected" or "projected"; never "will".
4. Months may be written only as they appear in the rows (YYYY-MM). Write no other number.
5. No headings, no lists, no markdown. Stay within the word limit.

Respond with ONLY a JSON object: {"text": "<answer>", "numbers_used": [{"value": <number>,
"fact_key": "<key>"}, ...]}"""
