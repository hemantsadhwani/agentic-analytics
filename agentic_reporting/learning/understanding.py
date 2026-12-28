"""Every decision code takes about a question before any model runs, as plain data."""

from __future__ import annotations

from datetime import date
from typing import Any

from agentic_reporting import chat, forecast_chat, graph_chat
from agentic_reporting.investigate import gate
from agentic_reporting.learning.targets import Vocabulary
from agentic_reporting.schema_graph import link
from agentic_reporting.timeframe import resolve, resolve_two, time_grain
from agentic_reporting.values import filters_from

_ANCHOR = date(2013, 11, 29)                       # any fixed day: the same one on both sides


def understanding(question: str, vocabulary: Vocabulary) -> dict[str, Any]:
    """Its route, metric, names, dates and groupings, and the words left over. Two can be compared."""
    matches = vocabulary.index.match(question)
    rest = chat._without_spans(question, [(m.start, m.end) for m in matches])
    explained = vocabulary.index.explained(matches) | chat._time_words(rest)
    explained |= {m.group(1) for m in chat._TOP_N_RE.finditer(question)}
    read = link(question, vocabulary.schema, filter_columns=[m.column for m in matches],
                explained_words=explained)
    period, periods, grain = resolve(rest, _ANCHOR), resolve_two(rest, _ANCHOR), time_grain(rest)
    return {"text": question, "forecast": forecast_chat.is_forecast_question(question),
            "graph": graph_chat.is_graph_question(question), "why": gate.is_why(question),
            "metrics": read.metrics, "ties": read.metric_ties, "clarify": read.clarify,
            "tables": read.tables, "dimensions": read.dimensions, "unreachable": read.unreachable,
            "filters": filters_from(matches), "left_over": read.unexplained,
            "period": period.to_dict() if period else None, "grain": grain.phrase if grain else None,
            "periods": [periods.primary.to_dict(), periods.second.to_dict()] if periods else None}


def fully_read(question: str, vocabulary: Vocabulary) -> bool:
    """Does the product know every word of this question? The words that make it a "why" or a forecast
    question are known to those routes, and the graph route reads its own."""
    read = understanding(question, vocabulary)
    left = set(read["left_over"])
    if read["why"]:
        left -= gate.VOCAB
    if read["forecast"]:
        left -= forecast_chat.VOCAB
    return not left or bool(read["graph"] and not read["metrics"])
