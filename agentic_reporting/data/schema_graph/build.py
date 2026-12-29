"""Build the graph of one database from its metadata and the metrics file. No data row is read."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import networkx as nx

from agentic_reporting.core.text import quote_identifier
from agentic_reporting.data.query import connect_ro
from agentic_reporting.data.schema_graph.link_result import JoinStep
from agentic_reporting.data.schema_graph.metrics_file import (
    DEFAULT_METRICS,
    Metric,
    load_ambiguous,
    load_datasets,
    load_dimensions,
    load_metrics,
)

DEFAULT_GRAPH_OUT = Path(".agentic_reporting") / "schema_graph.json"


def _join_id(lt: str, lc: str, rt: str, rc: str) -> str:
    return f"join:{lt}.{lc}={rt}.{rc}"


def _add_join(g: nx.DiGraph, step: JoinStep) -> None:
    """A join node between two columns, unless the same join (either way round) is there."""
    jid = _join_id(step.left_table, step.left_column, step.right_table, step.right_column)
    if jid in g or _join_id(step.right_table, step.right_column, step.left_table, step.left_column) in g:
        return
    g.add_node(jid, kind="join", left_table=step.left_table, left_column=step.left_column,
               right_table=step.right_table, right_column=step.right_column, source=step.source)
    g.add_edge(jid, f"column:{step.left_table}.{step.left_column}", kind="joins_on")
    g.add_edge(jid, f"column:{step.right_table}.{step.right_column}", kind="joins_on")


def _add_datasets(g: nx.DiGraph, metrics_path: str | Path) -> None:
    """Declared joins of each dataset whose view is in this database; the rest are skipped."""
    kept = []
    for d in load_datasets(metrics_path):
        if f"table:{d.name}" not in g:
            continue
        if d.complete_by and f"column:{d.name}.{d.complete_by}" not in g:
            raise ValueError(f"dataset {d.name}: complete_by column {d.complete_by} is not in the view")
        for left, right in d.joins:
            if f"column:{left}" in g and f"column:{right}" in g:
                _add_join(g, JoinStep(*left.split(".", 1), *right.split(".", 1), "declared"))
        kept.append(d.model_dump())
    g.graph["datasets"] = kept


@dataclass
class _SqliteSchema:
    """What SQLite's metadata says: the tables and views, their columns, their foreign keys."""
    tables: list[str]
    views: set[str]
    columns: dict[str, list[tuple[str, str, bool]]]       # table -> (name, type, primary key)
    foreign_keys: list[JoinStep]


def _parent_column(parent_column: str | None, parent_columns: list[tuple[str, str, bool]]) -> str | None:
    """The column a foreign key points at: the one it names, else the parent's primary key."""
    if parent_column:
        return parent_column
    return next((name for name, _, is_pk in parent_columns if is_pk), None)


def _read_schema(db_path: str | Path) -> _SqliteSchema:
    """Tables, views, columns and foreign keys from SQLite metadata only (no data row)."""
    conn = connect_ro(db_path)
    try:
        listed = conn.execute(
            "SELECT name, type FROM sqlite_master WHERE type IN ('table', 'view') "
            "AND name NOT LIKE 'sqlite_%' AND name <> '_published' ORDER BY name").fetchall()
        tables = [r[0] for r in listed]
        views = {r[0] for r in listed if r[1] == "view"}
        cols: dict[str, list[tuple[str, str, bool]]] = {}
        raw_fks: list[tuple[str, str, str, str | None]] = []
        for t in tables:
            info = conn.execute(f"PRAGMA table_info({quote_identifier(t)})").fetchall()
            cols[t] = [(r[1], (r[2] or "").upper(), bool(r[5])) for r in info]
            # (id, seq, parent table, child column, parent column or NULL = parent's PK, ...)
            raw_fks += [(t, r[3], r[2], r[4])
                        for r in conn.execute(f"PRAGMA foreign_key_list({quote_identifier(t)})").fetchall()]
    finally:
        conn.close()
    fks = []
    for t, c, parent, pcol in raw_fks:
        parent_column = _parent_column(pcol, cols.get(parent, []))
        if parent_column:
            fks.append(JoinStep(t, c, parent, parent_column, "foreign_key"))
    return _SqliteSchema(tables, views, cols, fks)


def _add_tables(g: nx.DiGraph, schema: _SqliteSchema) -> None:
    """A node per table (or view) and per column, joined by ``has_column`` edges."""
    for t in schema.tables:
        g.add_node(f"table:{t}", kind="table", name=t, view=t in schema.views)
        for c, ctype, pk in schema.columns[t]:
            g.add_node(f"column:{t}.{c}", kind="column", table=t, name=c, type=ctype, pk=pk)
            g.add_edge(f"table:{t}", f"column:{t}.{c}", kind="has_column")


def _is_primary_key(column: str, table_columns: list[tuple[str, str, bool]]) -> bool:
    """True if ``column`` is a primary-key column of the table these columns belong to."""
    return any(name == column and is_pk for name, _, is_pk in table_columns)


def _add_joins(g: nx.DiGraph, schema: _SqliteSchema) -> None:
    """Joins from foreign keys, then inferred ones: a shared ``*_id`` column that is the
    primary key of exactly one side."""
    for step in schema.foreign_keys:
        if (f"column:{step.left_table}.{step.left_column}" in g
                and f"column:{step.right_table}.{step.right_column}" in g):
            _add_join(g, step)
    for t in schema.tables:
        for c, _, pk in schema.columns[t]:
            if pk or not c.endswith("_id"):
                continue
            for t2 in schema.tables:
                if t2 != t and _is_primary_key(c, schema.columns[t2]):
                    _add_join(g, JoinStep(t, c, t2, c, "name"))


def _metrics_in_database(g: nx.DiGraph, metrics_path: str | Path) -> list[Metric]:
    """Governed metrics whose table, input columns and time column are all in this database."""
    loaded: list[Metric] = []
    for m in load_metrics(metrics_path):
        cols_ok = all(ref.startswith("metric:") or f"column:{ref}" in g for ref in m.derives_from)
        time_ok = m.time_column is None or f"column:{m.time_column}" in g
        if f"table:{m.table}" in g and cols_ok and time_ok:
            loaded.append(m)
    return loaded


def _input_metrics_loaded(metric: Metric, names: set[str]) -> bool:
    """True if every metric this one derives from is among ``names``."""
    inputs = [ref[len("metric:"):] for ref in metric.derives_from if ref.startswith("metric:")]
    return all(name in names for name in inputs)


def _add_metrics(g: nx.DiGraph, metrics: list[Metric]) -> None:
    """A node per metric, its ``derives_from`` edges, and a term node per synonym."""
    for m in metrics:
        g.add_node(f"metric:{m.name}", kind="metric", **m.model_dump())
    for m in metrics:
        for ref in m.derives_from:
            target = ref if ref.startswith("metric:") else f"column:{ref}"
            g.add_edge(f"metric:{m.name}", target, kind="derives_from")
        for syn in m.synonyms:
            term = f"term:{syn.lower()}"
            g.add_node(term, kind="term", phrase=syn.lower())
            g.add_edge(term, f"metric:{m.name}", kind="synonym_of")


def build_schema_graph(db_path: str | Path, metrics_path: str | Path = DEFAULT_METRICS) -> nx.DiGraph:
    """Tables, views, columns, join keys and governed metrics of one SQLite database, as a graph."""
    g = nx.DiGraph(db=Path(db_path).name, metrics_file=Path(metrics_path).name)
    schema = _read_schema(db_path)
    _add_tables(g, schema)
    _add_joins(g, schema)
    _add_datasets(g, metrics_path)

    in_database = _metrics_in_database(g, metrics_path)
    # An ambiguous word is kept if its options are in this database (inputs not checked).
    names = {m.name for m in in_database}
    _add_metrics(g, [m for m in in_database if _input_metrics_loaded(m, names)])
    g.graph["ambiguous"] = [a.model_dump() for a in load_ambiguous(metrics_path)
                            if all(o in names for o in a.options)]
    g.graph["dimensions"] = [d.model_dump() for d in load_dimensions(metrics_path)
                             if f"column:{d.column}" in g]
    return g


def to_json(g: nx.DiGraph) -> dict[str, Any]:
    """Stable, human-readable JSON: sorted nodes and edges, every attribute kept."""
    return {
        "graph": dict(g.graph),
        "nodes": [{"id": n, **g.nodes[n]} for n in sorted(g.nodes)],
        "edges": [{"source": u, "target": v, **d} for u, v, d in sorted(g.edges(data=True))],
    }


def write_json(g: nx.DiGraph, path: str | Path = DEFAULT_GRAPH_OUT) -> Path:
    """Write the graph as JSON; return where it went."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(to_json(g), indent=2) + "\n", encoding="utf-8")
    return path


def summary(g: nx.DiGraph) -> str:
    """How many nodes and edges of each kind, in one line."""
    kinds = [d["kind"] for _, d in g.nodes(data=True)]
    edges = [d["kind"] for _, _, d in g.edges(data=True)]
    n = ", ".join(f"{kinds.count(k)} {k}s" for k in ("table", "column", "join", "metric", "term"))
    e = ", ".join(f"{edges.count(k)} {k}" for k in ("has_column", "joins_on", "derives_from",
                                                    "synonym_of"))
    return f"{n}; edges: {e}"
