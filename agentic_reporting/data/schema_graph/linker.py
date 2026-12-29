"""Link a question to the graph: the three steps in order, then the confidence."""

from __future__ import annotations

import networkx as nx

from agentic_reporting.data.schema_graph.candidates import (
    Linking,
    add_columns_by_name,
    add_dimensions,
    add_filter_columns,
    add_metric,
    add_tables_by_name,
)
from agentic_reporting.data.schema_graph.join_path import link_tables
from agentic_reporting.data.schema_graph.link_result import LinkResult
from agentic_reporting.data.schema_graph.metric_match import read_metric
from agentic_reporting.data.schema_graph.words import TIME_WORDS, tokens

# confidence = W_METRIC·[metric found] + W_JOINED·[every candidate table joined]
#            + W_COVERAGE·(share of content words explained by a node or a time word)
W_METRIC, W_JOINED, W_COVERAGE = 0.4, 0.3, 0.3


def _confidence(res: LinkResult, qset: set[str], explained: set[str]) -> float:
    """The documented heuristic: a metric found, every table joined, words explained."""
    coverage = 1.0 if not qset else len(qset & explained) / len(qset)
    return round(W_METRIC * bool(res.metrics) + W_JOINED * (not res.unreachable)
                 + W_COVERAGE * coverage, 2)


def _add_named_tables(state: Linking, g: nx.DiGraph, q: list[str], metric_words: set[str]) -> None:
    """Steps 1b and 2: the dimensions, tables and columns the question names in words."""
    # 1b. Dimensions (``dimensions:`` in the metrics file): a governed word for the column to
    #     group or slice by. "category" alone is the product category; "promotion category"
    #     is the promotion's (the longer phrase claims the word first). A word a dimension
    #     claimed is not linked again by table or column name below, so a bare "category"
    #     can no longer land on whichever table happens to have a *Category column.
    dim_words = add_dimensions(state, g, q, metric_words)

    # 2. Tables and columns by name. Key columns (*_id) are linked only through joins. A
    #    column links only if every significant part of its name is in the question
    #    ("unit price", not just "units"); a part equal to its own table's name ("customer"
    #    in customers.customer_name) and generic parts (id, name, at) do not count.
    qset = set(q)
    table_words = add_tables_by_name(state, g, qset, metric_words, dim_words)
    add_columns_by_name(state, g, qset, dim_words, table_words)


def link(question: str, g: nx.DiGraph, *, metric: str | None = None,
         filter_columns: list[str] | None = None, explained_words: set[str] | None = None,
         ) -> LinkResult:
    """Deterministic schema linking: candidates by lexical overlap, joins by shortest path.

    ``metric`` forces the primary metric (the user's answer to a clarifying question).
    ``filter_columns`` (``table.column``) are columns a resolved value sits in: their tables
    join the candidates. ``explained_words`` are word stems already understood elsewhere
    (a resolved value, a resolved time phrase).
    """
    q = tokens(question)
    qset = set(q)
    res = LinkResult(question=question)
    state = Linking(res, set(qset & TIME_WORDS) | (set(explained_words or ()) & qset))

    # 1. Metrics: a name or synonym matches if all its word stems are in the question.
    #    A match is "own" when it needs no word that sits inside a column or table name in
    #    the question ("sales" in "by sales territory region" belongs to the column). An own
    #    match beats one that borrows such a word, whatever their lengths: "total units by
    #    sales territory region" is total units, not "total ... sales" (ADR-0034, defect b).
    reading = read_metric(q, g, metric)
    res.metric_ties = reading.ties
    res.clarify = reading.clarify
    state.explained |= reading.words
    metric_words = reading.metric_words

    add_filter_columns(state, g, filter_columns or [])
    if reading.name:
        add_metric(state, g, reading)

    _add_named_tables(state, g, q, metric_words)

    # 3. Join path: shortest path from the anchor along joins, many side → one side only.
    if state.tables:
        link_tables(state, g)

    res.unexplained = [word for word in dict.fromkeys(q) if word not in state.explained]
    if res.tables:
        res.confidence = _confidence(res, qset, state.explained)
    return res
