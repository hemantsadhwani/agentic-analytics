"""Link, step 3: how the candidate tables are joined, and which columns the SQL writer may see."""

from __future__ import annotations

import networkx as nx

from agentic_reporting.data.schema_graph.candidates import _Linking
from agentic_reporting.data.schema_graph.link_result import JoinStep
from agentic_reporting.data.schema_graph.words import is_key, is_label


def _pick_anchor_table(metrics: list[str], hits: dict[str, int], candidate_tables: list[str],
                       g: nx.DiGraph) -> str:
    """The table the join path starts from: the metric's table, else the best word match."""
    if metrics:
        return g.nodes[f"metric:{metrics[0]}"]["table"]
    if hits:
        return min(hits, key=lambda table: (-hits[table], table))
    return candidate_tables[0]


def _table_graph(g: nx.DiGraph, anchor: str, one_way: bool) -> nx.Graph:
    """Tables joined by the schema's joins: many side → one side only when ``one_way``."""
    table_graph = nx.DiGraph()
    table_graph.add_node(anchor)
    for node, data in g.nodes(data=True):
        if data["kind"] == "join":
            table_graph.add_edge(data["left_table"], data["right_table"], join=node)
    return table_graph if one_way else table_graph.to_undirected()


def _follow_path(state: _Linking, g: nx.DiGraph, table_graph: nx.Graph, path: list[str],
                 tables: list[str]) -> None:
    """The tables (added to ``tables``) and join steps along one path from the anchor."""
    res = state.result
    for left, right in zip(path, path[1:], strict=False):
        for table in (left, right):
            if table not in tables:
                tables.append(table)
                res.evidence.setdefault(f"table:{table}", "on the join path")
        data = g.nodes[table_graph.edges[left, right]["join"]]
        step = JoinStep(data["left_table"], data["left_column"], data["right_table"],
                        data["right_column"], data["source"])
        if step not in res.join_path:
            res.join_path.append(step)
            state.add_column(f"{step.left_table}.{step.left_column}")
            state.add_column(f"{step.right_table}.{step.right_column}")


def _join_tables(state: _Linking, g: nx.DiGraph, anchor: str) -> list[str]:
    """Each candidate table joined to the anchor by the shortest path; the tables in path order.
    A lookup with no measure cannot fan out a sum, so it may join either way."""
    res = state.result
    table_graph = _table_graph(g, anchor, one_way=bool(res.metrics))
    tables = [anchor]
    for table in state.tables:
        if table == anchor:
            continue
        try:
            path = nx.shortest_path(table_graph, anchor, table)
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            res.unreachable.append(table)
            continue
        _follow_path(state, g, table_graph, path, tables)
    return tables


def _label_columns(g: nx.DiGraph, table: str) -> list[str]:
    """A table's label columns (``*_name``, ``*Name``), else its text columns that are not keys."""
    columns = [g.nodes[n] for n in g.successors(f"table:{table}")]
    labels = [c["name"] for c in columns if is_label(c["name"])]
    return labels or [c["name"] for c in columns if not is_key(c["name"]) and c["type"] == "TEXT"]


def _has_content_column(columns: list[str], table: str) -> bool:
    """True if one of ``columns`` (``table.column``) is a column of ``table`` and not a key."""
    for column in columns:
        table_name, column_name = column.split(".", 1)
        if table_name == table and not is_key(column_name):
            return True
    return False


def _link_tables(state: _Linking, g: nx.DiGraph) -> None:
    """The join path from the anchor, then the columns the SQL writer may see."""
    res = state.result
    anchor = _pick_anchor_table(res.metrics, state.hits, state.tables, g)
    tables = _join_tables(state, g, anchor)
    res.tables = tables
    # A table linked only by its name gets its label column(s) (*_name, *Name; else its
    # text columns) so the answer can say which team or region, not just which key. A
    # table that is only on the join path gets none: nobody asked for its names, and
    # offering them ("Sales by category": product, model, subcategory names) invites the
    # writer to group by the wrong one.
    for table in tables:
        if table in state.tables and not _has_content_column(state.columns, table):
            for name in _label_columns(g, table):
                state.add_column(f"{table}.{name}")
    res.columns = [c for c in state.columns if c.split(".", 1)[0] in tables]
    res.column_types = {c: g.nodes[f"column:{c}"]["type"] for c in res.columns}
