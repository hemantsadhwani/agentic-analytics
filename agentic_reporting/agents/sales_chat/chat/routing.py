"""Which route answers a question: forecast, investigation, question reader, graph, documents or SQL."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentic_reporting.agents.sales_chat.chat.answer import ChatAnswer
from agentic_reporting.agents.sales_chat.chat.database import knowledge
from agentic_reporting.agents.sales_chat.chat.documents import documents_answer
from agentic_reporting.agents.sales_chat.chat.request import Asked, AskOptions, Warehouse
from agentic_reporting.agents.sales_chat.chat.sql_answer import answer_from_sql
from agentic_reporting.agents.sales_chat.chat.words import (
    TOP_N_RE,
    _time_words,
    _without_spans,
    not_understood,
)
from agentic_reporting.agents.sales_chat.understood import reader_line
from agentic_reporting.core import progress
from agentic_reporting.data.schema_graph import LinkResult, link


def answer_by_route(question: str, db: str | Path, sql_provider: Any, answer_provider: Any,
                    options: AskOptions) -> ChatAnswer:
    """The routes after the guards: forecast, understand, ask back, investigate, read, route."""
    g, idx = knowledge(db, options.metrics_path)
    warehouse = Warehouse(db, g, idx)
    metric = options.metric
    from agentic_reporting.agents.sales_chat import forecast_chat
    if forecast_chat.is_forecast_question(question):
        return forecast_chat.forecast_answer(question, warehouse, options.forecasts, answer_provider)
    with progress.stage("understand"):
        matches = idx.match(question)
        rest = _without_spans(question, [(m.start, m.end) for m in matches])
        explained = idx.explained(matches) | _time_words(rest)
        explained |= {m.group(1) for m in TOP_N_RE.finditer(question)}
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
        from agentic_reporting.agents.sales_chat import graph_chat
        if graph_chat.is_graph_question(question):
            return False
    return bool(lr.unexplained or not lr.metrics or lr.metric_ties)


def _reader_answer(question: str, warehouse: Warehouse, reader: Any,
                   answer_provider: Any) -> tuple[ChatAnswer | None, Any]:
    """Read, check, compile, answer. (None, reading) means: give today's answer."""
    from agentic_reporting.agents.sales_chat.reader import check_request, settle_columns, to_link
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
    ans = answer_from_sql(warehouse, Asked(question, lr, matches, rest), None, answer_provider,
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
        from agentic_reporting.agents.sales_chat import graph_chat
        if graph_chat.is_graph_question(question):
            ans = graph_chat.graph_answer(question, warehouse.index, graph, warehouse.db)
            if ans.status == "answered" or documents is None:
                return ans
    if not lr.metrics and documents is not None:
        return documents_answer(question, asked.matches, documents, options.readers)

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
    return answer_from_sql(warehouse, asked, sql_provider, answer_provider)
