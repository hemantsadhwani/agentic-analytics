"""Link, step 2: the tables and columns the question's words point at."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import networkx as nx

from agentic_reporting.data.schema_graph.link_result import LinkResult
from agentic_reporting.data.schema_graph.metric_match import MetricReading
from agentic_reporting.data.schema_graph.words import (
    GENERIC,
    TABLE_PREFIXES,
    TIME_WORDS,
    contiguous,
    is_key,
    tokens,
)


def _metric_closure(g: nx.DiGraph, name: str) -> list[str]:
    """``name`` then every metric it derives from (depth first, no repeats)."""
    out: list[str] = []
    stack = [f"metric:{name}"]
    while stack:
        node = stack.pop(0)
        if node in out:
            continue
        out.append(node)
        stack += [v for _, v, d in g.out_edges(node, data=True)
                  if d["kind"] == "derives_from" and g.nodes[v]["kind"] == "metric"]
    return [n[len("metric:"):] for n in out]


METRIC_FIELDS = ("label", "expression", "grain", "time_column", "description", "owner", "unit")


@dataclass
class Linking:
    """A link being built: the result, the candidate tables and columns in the order they were
    found (no repeats), name-word hits per table, and the question words explained so far."""
    result: LinkResult
    explained: set[str]
    tables: list[str] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    hits: dict[str, int] = field(default_factory=dict)

    def add_table(self, table: str) -> None:
        """Add a candidate table once."""
        if table not in self.tables:
            self.tables.append(table)

    def add_column(self, column: str) -> None:
        """Add a candidate column once."""
        if column not in self.columns:
            self.columns.append(column)

    def count_hits(self, table: str, words: int) -> None:
        """Count the question words that named this table or one of its columns."""
        self.hits[table] = self.hits.get(table, 0) + words


def add_filter_columns(state: Linking, g: nx.DiGraph, filter_columns: list[str]) -> None:
    """The columns a resolved value sits in, and their tables."""
    for column in filter_columns:
        if f"column:{column}" in g:
            state.add_table(column.split(".", 1)[0])
            state.add_column(column)
            state.result.evidence.setdefault(f"column:{column}", "a value in the question")


def add_metric(state: Linking, g: nx.DiGraph, reading: MetricReading) -> None:
    """The picked metric and every metric it derives from, with their tables and columns."""
    res = state.result
    res.evidence[f"metric:{reading.name}"] = f"matched {reading.phrase!r}"
    for name in _metric_closure(g, reading.name):
        data = g.nodes[f"metric:{name}"]
        res.metrics.append(name)
        res.metric_definitions[name] = {key: data[key] for key in METRIC_FIELDS}
        state.add_table(data["table"])
        for ref in data["derives_from"]:
            if not ref.startswith("metric:"):
                state.add_table(ref.split(".", 1)[0])
                state.add_column(ref)
        if data["time_column"]:
            state.add_column(data["time_column"])


def _dimension_phrases(g: nx.DiGraph, q: list[str], metric_words: set[str]) -> list[tuple[str, dict]]:
    """(phrase, dimension) for each governed dimension phrase found in the question as one run,
    longest first, file order breaking ties. A phrase that is only the metric's words is skipped."""
    found: list[tuple[int, int, str, dict[str, Any]]] = []
    for order, dimension in enumerate(g.graph.get("dimensions", [])):
        for phrase in [dimension["label"], *dimension["synonyms"]]:
            phrase_words = tokens(phrase)
            if contiguous(phrase_words, q) and not set(phrase_words) <= metric_words:
                found.append((len(phrase_words), -order, phrase, dimension))
    ranked = sorted(found, key=lambda entry: entry[:2], reverse=True)
    return [(phrase, dimension) for _, _, phrase, dimension in ranked]


def add_dimensions(state: Linking, g: nx.DiGraph, q: list[str], metric_words: set[str]) -> set[str]:
    """Governed dimensions the question groups or slices by; returns the words they claimed."""
    res = state.result
    dim_words: set[str] = set()
    for phrase, dimension in _dimension_phrases(g, q, metric_words):
        phrase_words = set(tokens(phrase))
        if phrase_words & dim_words:
            continue
        dim_words |= phrase_words
        if any(x["column"] == dimension["column"] for x in res.dimensions):
            continue
        state.add_table(dimension["column"].split(".", 1)[0])
        state.add_column(dimension["column"])
        res.dimensions.append({"phrase": phrase, "column": dimension["column"],
                               "label": dimension["label"]})
        res.evidence[f"column:{dimension['column']}"] = f"governed dimension {phrase!r}"
    state.explained |= dim_words
    return dim_words


def add_tables_by_name(state: Linking, g: nx.DiGraph, qset: set[str], metric_words: set[str],
                       dim_words: set[str]) -> set[str]:
    """Tables whose name words are all in the question; returns those words."""
    table_words: set[str] = set()
    for node, data in g.nodes(data=True):
        if data["kind"] != "table" or data.get("view"):   # a view is reached through its metrics
            continue
        name_words = set(tokens(data["name"])) - TABLE_PREFIXES
        if not name_words or not name_words <= qset:
            continue
        if name_words <= metric_words:     # "reseller sales" names a metric, not DimReseller
            continue
        if name_words <= dim_words:        # "product category" was read as a dimension
            continue
        table_words |= name_words
        state.add_table(data["name"])
        state.count_hits(data["name"], len(name_words))
        state.result.evidence[node] = f"table name {data['name']!r}"
    state.explained |= table_words
    return table_words


@dataclass
class _ColumnHit:
    """A column whose significant name words are all in the question."""
    node: str
    table: str
    name: str
    words: set[str]


def _column_words(data: dict[str, Any]) -> set[str]:
    """The significant words of a column's name: not generic, not its own table's name."""
    own = set(tokens(data["table"])) - TABLE_PREFIXES
    return {word for word in tokens(data["name"]) if word not in GENERIC and word not in own}


def _column_hits(g: nx.DiGraph, qset: set[str], candidate_tables: list[str], dim_words: set[str],
                 table_words: set[str]) -> list[_ColumnHit]:
    """Columns (not keys) whose every significant name word is in the question."""
    hits = []
    for node, data in g.nodes(data=True):
        if data["kind"] != "column" or is_key(data["name"]):
            continue
        words = _column_words(data)
        if not words or not words <= qset:       # every significant part, not one
            continue
        if words <= TIME_WORDS:                  # "month" is a time phrase, not DimDate
            continue
        if words <= dim_words:                   # a governed dimension decided these words
            continue
        if words <= table_words and data["table"] not in candidate_tables:
            continue                             # "product category" is DimProductCategory
        hits.append(_ColumnHit(node, data["table"], data["name"], words))
    return hits


def add_columns_by_name(state: Linking, g: nx.DiGraph, qset: set[str], dim_words: set[str],
                        table_words: set[str]) -> None:
    """Columns by name; a hit whose words are inside another hit's words loses."""
    hits = _column_hits(g, qset, state.tables, dim_words, table_words)
    for hit in hits:
        if any(hit.words < other.words for other in hits):
            continue                             # "type" loses to "business type"
        state.explained |= hit.words
        state.add_table(hit.table)
        state.add_column(f"{hit.table}.{hit.name}")
        state.count_hits(hit.table, len(hit.words))
        state.result.evidence.setdefault(hit.node, f"column word {sorted(hit.words)[0]!r}")
