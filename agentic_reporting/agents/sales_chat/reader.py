"""The question reader (ADR-0032): a tuned small model reads words, code checks every part.

Word matching (``values`` + ``timeframe`` + ``schema_graph.link``) runs first, as before. Only
where it gives up ("not understood": a word it cannot place, or no metric) or where two metric
phrases tie, ``chat`` asks the reader for a second reading:

1. **Read.** One call to the reader model: question in, one ``ReadRequest`` out (metric,
   group-by columns, filter PHRASES, the time PHRASE, grain, comparison, ranking). The model
   writes no SQL and no dates (``read_request``). ``providers.plain_json`` reads a ranking
   written in sort words and asks an invalid reply once more, inside the one time limit.
2. **Settle** (``settle_columns``): a filter value read in the wrong column moves to its only column.
   **Check** (``check_request``), in code, with the product's own parsers:
   * names: the metric is governed in this database; every column exists and is not a key;
     every column is reachable from the metric's table along joins many side to one side
     (the fan-trap rule ``link`` applies);
   * values: every filter phrase is in the question and is a value of its column in the value
     index; every value the index finds in the question is used by a filter (a dropped value
     is a dropped filter: a bigger question answered);
   * time: ``timeframe.resolve`` / ``resolve_two`` / ``time_grain`` on the question find
     exactly the phrase, the comparison and the grain the reading says (or none);
   * ranking: N is written in the question, and its words do not say the other direction.
3. **Hand off.** A checked reading becomes a ``LinkResult`` through ``link`` itself (metric
   forced, the columns joined by its join rules); ``sql_compile`` writes the SQL in code; the
   same guarded, read-only path runs it; the answer is checked as any other.

Anything else (no reader configured, invalid output, a timeout, the model down, an ask-back or
a refusal, a failed check, a compiler refusal) returns today's answer. The reader can add
answers; it cannot make an answer worse than the product gives without it.

Configuration (``reader_from_env``): ``READER_MODEL_ID`` = a Bedrock model id or custom-model
deployment ARN (the tuned Nova Micro; the region is taken from the ARN), or ``fake``; empty
or unset = off. ``READER_URL`` = an OpenAI-compatible server (vLLM) instead of Bedrock, with
``READER_MODEL_ID`` as its model name. ``READER_TIMEOUT_S`` (default 4).
"""

from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any, Protocol

import networkx as nx

from agentic_reporting.agents.sales_chat.metric_words import metric_words_ok, ranking_direction, refusal_words
from agentic_reporting.agents.sales_chat.read_request import ReadRequest
from agentic_reporting.agents.sales_chat.timeframe import resolve, resolve_two, time_grain
from agentic_reporting.data.schema_graph import LinkResult, is_key, link, split_camel
from agentic_reporting.data.values import ValueIndex, ValueMatch, norm

DEFAULT_TIMEOUT_S = 4.0
MODEL_READING = "model reading, checked"
_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’][A-Za-z]+)?")
_NUM_RE = re.compile(r"[a-z]+|\d+")
_PROBE = date(2000, 1, 1)          # which words are time words does not depend on the anchor
NUMBER_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven",
                8: "eight", 9: "nine", 10: "ten", 11: "eleven", 12: "twelve", 15: "fifteen",
                20: "twenty", 25: "twenty-five", 50: "fifty", 100: "hundred"}


@dataclass
class Reading:
    """One reading, from one reader call or two (an invalid reply is asked once more): the
    request (None if no reply was a valid request), what went wrong, and what it cost.
    ``outcome`` is set by ``chat``: answered, invalid, error, ask_back, refuse, failed_check,
    refused_sql."""
    request: ReadRequest | None
    model: str
    error: str | None = None
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    api_calls: int = 0
    respelled: bool = False                      # code read the ranking's sort words ("desc")
    outcome: str = ""
    problems: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["request"] = self.request.model_dump(mode="json") if self.request else None
        return d


def audit_fields(reading: dict[str, Any] | None) -> dict[str, Any]:
    """What the log line of an answer says about its reading (``Reading.to_dict``)."""
    found = reading or {}
    return {"reader": found.get("outcome"), "reader_calls": found.get("api_calls", 0),
            "reader_respelled": found.get("respelled", False)}


class Reader(Protocol):
    model: str

    def read(self, question: str) -> Reading: ...


# --- checks -------------------------------------------------------------------------------

def _words(text: str) -> tuple[str, ...]:
    """Word stems as the value index keys them (``values.norm``)."""
    return norm(text)


def reachable(g: nx.DiGraph, table: str) -> set[str]:
    """Tables reachable from ``table`` along joins, many side to one side only (no fan trap)."""
    tg = nx.DiGraph()
    tg.add_node(table)
    for _, d in g.nodes(data=True):
        if d["kind"] == "join":
            tg.add_edge(d["left_table"], d["right_table"])
    return set(nx.descendants(tg, table)) | {table}


def values_for(idx: ValueIndex, column: str, phrase: str) -> list[str]:
    """The values of ``column`` that ``phrase`` names, by the value index's own lookup."""
    return sorted({v for o, v in idx.lookup.get(_words(phrase), [])
                   if idx.entities[o].column == column})


def _columns_of(idx: ValueIndex, phrase: str) -> list[str]:
    """Every column that has ``phrase`` as a value."""
    return sorted({idx.entities[order].column for order, _ in idx.lookup.get(_words(phrase), [])})


def settle_columns(req: ReadRequest | None, idx: ValueIndex) -> ReadRequest | None:
    """The reading with each misplaced filter value moved to the only column that has it:
    "Pacific" read as a region is a territory group. A value of two columns is never moved."""
    if req is None:
        return None
    filters = []
    for read in req.filters:
        columns = _columns_of(idx, read.phrase)
        misplaced = len(columns) == 1 and columns[0] != read.column
        filters.append(read.model_copy(update={"column": columns[0]}) if misplaced else read)
    return req.model_copy(update={"filters": filters})


def _without(question: str, matches: list[ValueMatch]) -> str:
    """The question's words with the value matches removed (so "Discount-2002" is no year)."""
    words = _WORD_RE.findall(question.lower())
    return " ".join(w for i, w in enumerate(words)
                    if not any(m.start <= i < m.end for m in matches))


def _word_problems(question: str, req: ReadRequest) -> list[str]:
    """The question asks for nothing the service lacks, and its words name the metric read."""
    out = []
    if words := refusal_words(question):
        out.append(f"the question asks for what the service does not hold ({', '.join(words)})")
    if not metric_words_ok(question, req.metric):
        out.append(f"the question's words do not name {req.metric} (channel and measure)")
    return out


def _column_problems(req: ReadRequest, g: nx.DiGraph, metric_table: str) -> list[str]:
    """Every column read exists, is a name (not a key), is used once, and joins to the metric's
    table without repeating rows."""
    out = []
    cols = [*req.group_by, *(f.column for f in req.filters)]
    for c in cols:
        if f"column:{c}" not in g:
            out.append(f"column {c!r} does not exist")
        elif is_key(c.split(".", 1)[1]):
            out.append(f"column {c!r} is a key, not a name")
    if len(set(req.group_by)) != len(req.group_by):
        out.append("a group-by column is used twice")
    reach = reachable(g, metric_table)
    for c in cols:
        if f"column:{c}" in g and c.split(".", 1)[0] not in reach:
            out.append(f"{c} cannot be joined to {req.metric} without repeating rows")
    return out


def _filter_problems(question: str, req: ReadRequest, idx: ValueIndex,
                     matches: list[ValueMatch]) -> list[str]:
    """Each filter's phrase is in the question and names a value of its column; each value the
    index finds in the question is in the reading."""
    out = []
    q = question.lower()
    for f in req.filters:
        if f.phrase.lower() not in q:
            out.append(f"filter phrase {f.phrase!r} is not in the question")
        elif not values_for(idx, f.column, f.phrase):
            out.append(f"{f.phrase!r} is not a value of {f.column}")
    used = {w for f in req.filters for w in _words(f.phrase)}
    for m in matches:
        if not set(_words(m.phrase)) <= used:
            out.append(f"{m.phrase!r} ({m.label}) is in the question but not in the reading")
    return out


def _phrase_or_none(time_range: Any) -> str | None:
    """A time range's phrase, lower case; None for no range or an empty phrase."""
    if not time_range:
        return None
    return (time_range.phrase or "").lower() or None


def _time_problems(req: ReadRequest, rest: str) -> list[str]:
    """The reading's period (or two periods) is what the time rules read in the question."""
    one, two = resolve(rest, _PROBE), resolve_two(rest, _PROBE)
    want = (req.time or "").lower() or None
    if req.compare:
        if two is None or two.relation != req.compare:
            return [f"comparison {req.compare!r} is not what the time rules read "
                    f"({two.relation if two else 'none'})"]
        if (two.primary.phrase or "").lower() != want:
            return [f"first period {req.time!r} differs from the time rules "
                    f"({two.primary.phrase!r})"]
        return []
    if two is not None:
        return [f"the question compares two periods ({two.words!r}) but the reading does not"]
    if _phrase_or_none(one) != want:
        return [f"time {req.time!r} differs from the time rules ({one.phrase if one else None!r})"]
    return []


def _grain_problems(req: ReadRequest, rest: str) -> list[str]:
    """The reading's time grouping is what the time rules read."""
    grain = time_grain(rest)
    unit = grain.unit if grain else None
    if unit != req.grain:
        return [f"grain {req.grain!r} differs from the time rules ({unit!r})"]
    return []


def _rank_problems(req: ReadRequest, q: str) -> list[str]:
    """The question's words give the same direction, and N is written in it (a lone "which" or
    "what" counts as 1)."""
    if not req.rank:
        return []
    direction = ranking_direction(q)
    if direction and direction != req.rank.order:
        return [f"the question asks for the {direction}, not the {req.rank.order}"]
    n = req.rank.n
    words = set(_NUM_RE.findall(q))
    if str(n) in words or NUMBER_WORDS.get(n) in words:
        return []
    if n == 1 and re.search(r"\b(which|what)\b", q):
        return []
    return [f"rank size {n} is not in the question"]


def check_request(question: str, req: ReadRequest, g: nx.DiGraph,
                  idx: ValueIndex) -> list[str]:
    """Every reason the reading cannot be used; empty means it passed every check."""
    if req.status != "answer":
        return [f"the reader did not read an answer ({req.status}: {req.reason})"]
    node = g.nodes.get(f"metric:{req.metric}")
    if node is None:
        return [f"metric {req.metric!r} is not governed in this database"]
    matches = idx.match(question)
    rest = _without(question, matches)
    return [*_word_problems(question, req),
            *_column_problems(req, g, node["table"]),
            *_filter_problems(question, req, idx, matches),
            *_time_problems(req, rest),
            *_grain_problems(req, rest),
            *_rank_problems(req, question.lower())]


# --- hand-off -----------------------------------------------------------------------------

def _label(g: nx.DiGraph, idx: ValueIndex, column: str) -> str:
    for d in g.graph.get("dimensions", []):
        if d["column"] == column:
            return d["label"]
    try:
        return idx.label(column)
    except StopIteration:
        return split_camel(column.split(".", 1)[1]).lower()


def to_link(question: str, req: ReadRequest, g: nx.DiGraph,
            idx: ValueIndex) -> tuple[LinkResult, list[ValueMatch]]:
    """A checked reading as the ``LinkResult`` (and value matches) the SQL path takes.

    ``link`` does the joins: the metric is forced and the reading's columns are passed as
    filter columns, so the tables and the join path come from the same rules as every other
    question. ``link`` gets no question text: the reading alone says what was asked."""
    found = idx.match(question)
    matches: list[ValueMatch] = []
    for f in req.filters:
        span = next((m for m in found if set(_words(m.phrase)) <= set(_words(f.phrase))
                     or set(_words(f.phrase)) <= set(_words(m.phrase))), None)
        for v in values_for(idx, f.column, f.phrase):
            matches.append(ValueMatch(f.column, v, _label(g, idx, f.column), f.phrase,
                                      span.start if span else 0, span.end if span else 0))
    lr = link("", g, metric=req.metric,
              filter_columns=[*req.group_by, *(f.column for f in req.filters)])
    lr.question = question
    lr.unexplained = []
    lr.evidence[f"metric:{req.metric}"] = MODEL_READING
    lr.dimensions = [{"phrase": _label(g, idx, c), "column": c, "label": _label(g, idx, c),
                      "source": MODEL_READING} for c in req.group_by]
    lr.rank = req.rank.model_dump() if req.rank else None
    return lr, matches


# --- configuration ------------------------------------------------------------------------

def reader_from_env(env: dict[str, str] | None = None) -> Reader | None:
    """The reader named by ``READER_MODEL_ID`` (and ``READER_URL``), or None when unset."""
    e = os.environ if env is None else env
    model = (e.get("READER_MODEL_ID") or "").strip()
    if not model:
        return None
    from agentic_reporting.agents.sales_chat.fallback import FallbackReader
    from agentic_reporting.agents.sales_chat.plain_json import PlainJSONReader
    from agentic_reporting.core import tracing
    timeout = float(e.get("READER_TIMEOUT_S") or DEFAULT_TIMEOUT_S)
    if model == "fake":
        from agentic_reporting.agents.sales_chat.plain_json import FakeReaderProvider
        return FallbackReader(PlainJSONReader(tracing.wrap(FakeReaderProvider())), timeout)
    url = (e.get("READER_URL") or "").strip()
    if url:
        from agentic_reporting.core.providers.openai_compat_provider import OpenAICompatProvider
        provider: Any = OpenAICompatProvider(url, model)
    else:
        from agentic_reporting.core.providers.converse_provider import BedrockConverseProvider
        region = model.split(":")[3] if model.startswith("arn:aws:bedrock:") else None
        provider = BedrockConverseProvider(model=model, region=region)
    return FallbackReader(PlainJSONReader(tracing.wrap(provider)), timeout)
