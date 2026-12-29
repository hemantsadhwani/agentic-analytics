"""Write a plan into the database, read it back, compare the two, or drop it."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from agentic_reporting.data.graphdb.backends import GraphBackend, as_backend
from agentic_reporting.data.graphdb.naming import DEFAULT_NS, ident
from agentic_reporting.data.graphdb.plan import LPG, Node

BATCH = 1000


def _ref(ns: str, iri: str) -> dict[str, str]:
    """A node's keys: its iri (Neo4j) and its id ``<namespace>/<iri>`` (Neptune's ``~id``)."""
    return {"iri": iri, "id": f"{ns}/{iri}"}


def _batches(rows: list[Any]) -> Any:
    """The rows in pieces of ``BATCH``: one write each."""
    for i in range(0, len(rows), BATCH):
        yield rows[i:i + BATCH]


def _remove_stale_labels(b: GraphBackend, lpg: LPG, ns: str) -> None:
    """Remove from each stored node the labels the plan no longer gives it."""
    current = {r["iri"]: set(r["labels"]) - {ns} for r in b.read(
        f"MATCH (n:{ns}) RETURN n.iri AS iri, labels(n) AS labels")}
    stale: dict[str, list[str]] = defaultdict(list)
    for iri, n in sorted(lpg.nodes.items()):
        for lab in sorted(current.get(iri, set()) - set(n.labels)):
            stale[ident(lab)].append(iri)
    for lab, iris in stale.items():
        for batch in _batches([_ref(ns, i) for i in iris]):
            b.write(f"UNWIND $refs AS i MATCH {b.node(ns, 'n', 'i')} REMOVE n:{lab}", refs=batch)


def _merge_nodes(b: GraphBackend, lpg: LPG, ns: str) -> int:
    """MERGE every planned node with its properties and labels; return how many others were deleted."""
    groups: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    for iri, n in sorted(lpg.nodes.items()):
        groups[tuple(ident(lab) for lab in n.labels)].append({**_ref(ns, iri), "props": n.props})
    for labels, rows in groups.items():
        for batch in _batches(rows):
            b.write(f"UNWIND $rows AS r {b.merge_node(ns)} SET n = r.props SET n:{':'.join(labels)}",
                    rows=batch)
    plan_iris = sorted(lpg.nodes)
    return b.write(f"MATCH (n:{ns}) WHERE NOT n.iri IN $iris DETACH DELETE n RETURN count(*) AS n",
                   iris=plan_iris)[0]["n"]


def _merge_relationships(b: GraphBackend, lpg: LPG, ns: str) -> int:
    """MERGE every planned relationship; return how many relationships not in the plan were deleted."""
    by_type: dict[str, list[dict[str, Any]]] = {}
    for t, a, z in sorted(lpg.rels):
        by_type.setdefault(ident(t), []).append({"a": _ref(ns, a), "b": _ref(ns, z)})
    for t, pairs in by_type.items():
        for batch in _batches(pairs):
            b.write(f"UNWIND $pairs AS p MATCH {b.node(ns, 'a', 'p.a')} MATCH {b.node(ns, 'b', 'p.b')} "
                    f"MERGE (a)-[:{t}]->(b)", pairs=batch)
    return b.write(f"""MATCH (a:{ns})-[r]->(b:{ns})
        WHERE NOT type(r) IN $types OR NOT (type(r) + ' ' + a.iri + ' ' + b.iri) IN $keys
        DELETE r RETURN count(*) AS n""", types=sorted(by_type),
                   keys=sorted(f"{t} {a} {z}" for t, a, z in lpg.rels))[0]["n"]


def load(backend: Any, lpg: LPG, ns: str = DEFAULT_NS, database: str | None = None) -> dict[str, int]:
    """Write the plan into the namespace; idempotent (see module doc). Returns what changed."""
    b, ns = as_backend(backend, database), ident(ns)
    b.ensure_schema(ns)
    _remove_stale_labels(b, lpg, ns)
    deleted_nodes = _merge_nodes(b, lpg, ns)
    deleted_rels = _merge_relationships(b, lpg, ns)
    return {"nodes": len(lpg.nodes), "relationships": len(lpg.rels), "deleted_nodes": deleted_nodes,
            "deleted_relationships": deleted_rels}


def read_graph(backend: Any, ns: str = DEFAULT_NS, database: str | None = None) -> LPG:
    """Everything in the namespace, back as a plan (labels without the namespace label)."""
    b, ns = as_backend(backend, database), ident(ns)
    nodes = {}
    for r in b.read(f"MATCH (n:{ns}) RETURN n.iri AS iri, labels(n) AS labels, properties(n) AS props"):
        nodes[r["iri"]] = Node(tuple(sorted(lab for lab in r["labels"] if lab != ns)), dict(r["props"]))
    rels = {(r["t"], r["a"], r["b"]) for r in b.read(
        f"MATCH (a:{ns})-[r]->(b:{ns}) RETURN type(r) AS t, a.iri AS a, b.iri AS b")}
    dangling = b.read(f"MATCH (a:{ns})-[r]-(b) WHERE NOT b:{ns} RETURN count(r) AS n")
    if dangling[0]["n"]:
        raise ValueError(f"{dangling[0]['n']} relationship(s) leave the namespace {ns}")
    return LPG(nodes, rels)


def diff(expected: LPG, actual: LPG, limit: int = 10) -> list[str]:
    """Differences between two graphs: counts per label and type, then node and edge sets."""
    out: list[str] = []
    for kind, e, a in (("label", expected.node_counts(), actual.node_counts()),
                       ("type", expected.rel_counts(), actual.rel_counts())):
        for k in sorted(set(e) | set(a)):
            if e[k] != a[k]:
                out.append(f"{kind} {k}: expected {e[k]}, found {a[k]}")
    norm_e = {i: (tuple(sorted(n.labels)), n.props) for i, n in expected.nodes.items()}
    norm_a = {i: (tuple(sorted(n.labels)), n.props) for i, n in actual.nodes.items()}
    out += [f"node missing: {i}" for i in sorted(set(norm_e) - set(norm_a))][:limit]
    out += [f"node not in plan: {i}" for i in sorted(set(norm_a) - set(norm_e))][:limit]
    out += [f"node differs: {i}" for i in sorted(set(norm_e) & set(norm_a)) if norm_e[i] != norm_a[i]][:limit]
    out += [f"edge missing: {r}" for r in sorted(expected.rels - actual.rels)][:limit]
    out += [f"edge not in plan: {r}" for r in sorted(actual.rels - expected.rels)][:limit]
    return out


def drop(backend: Any, ns: str, database: str | None = None) -> None:
    """Delete a namespace's nodes and its constraint (the shared lookup indexes stay)."""
    b, ns = as_backend(backend, database), ident(ns)
    b.write(f"MATCH (n:{ns}) DETACH DELETE n")
    b.drop_schema(ns)
