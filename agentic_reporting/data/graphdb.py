"""ADR-0007 step 5 (ADR-0030): the knowledge graph in a graph database, queried with openCypher.

    python -m agentic_reporting.data.graphdb --db samples/adventureworks.sqlite          # load + check parity
    python -m agentic_reporting.data.graphdb --db samples/adventureworks.sqlite --check  # parity only

**Two servers, one dialect** (``GraphBackend``):

* **Amazon Neptune Analytics, as a graph session** (``NeptuneBackend``): the deployed store.
  ``NEPTUNE_GRAPH_ID`` names the graph; calls are signed with IAM (no password anywhere).
  The compute stops after a few idle minutes and the next query starts it again, so an idle
  graph costs only its storage. Read-only is the caller's IAM policy: the chat role holds
  ``NEPTUNE_READER_ACTIONS`` (ReadDataViaQuery, and StartGraph because a query wakes the
  compute) and nothing that writes.
* **Neo4j 5** (``Neo4jBackend``): the free test engine in CI (a service container). The
  connection comes only from ``NEO4J_URI``, ``NEO4J_USER``, ``NEO4J_PASSWORD``.

Every query here is written in the subset both run: no list properties (Neptune has none:
list values are one text, items joined by ``|``), static labels only, no constraint DDL
(Neptune's uniqueness is the node id ``~id``, set to ``<namespace>/<iri>``). Needs the optional
extra ``[graphdb]`` (neo4j driver, boto3, plus ``[ontology]``); tests skip without a server.

**One source of truth.** The property graph is converted from the RDF graph that
``ontology.py`` builds (instances + SKOS vocabulary), and its labels and relationship types
come from the OWL TBox, which is generated from ``specs/entities.yaml``. Nothing here names a
business class or relation by hand:

* **nodes**: every IRI typed with an OWL class of the TBox. Labels = the class and its
  superclasses (``:Product:ProductTaxonomyLevel:BusinessEntity``), plus one *namespace* label
  (default ``:AgenticKG``) so a load owns exactly its nodes and never touches anything else in
  the database. Properties: ``iri`` (unique per namespace), ``name`` (the value, the chunk
  title, or the metric name), ``column``, ``matchKey`` (the value index's key),
  ``scheme``, ``topConcept``; chunks add ``source`` and ``contentHash``; metrics add their
  governed fields and ``synonyms`` (``"gross profit|profit"``: test one with
  ``any(s IN split(m.synonyms, '|') WHERE ...)``).
* **relationships**: every triple whose predicate is an OWL object property of the TBox, typed
  by the property's name in upper snake case (``ar:inProductSubcategory`` →
  ``:IN_PRODUCT_SUBCATEGORY``, ``ar:mentions`` → ``:MENTIONS``); and ``skos:narrower`` from an
  ambiguous metric word to the metrics it may mean (``:NARROWER``). ``skos:broader`` between
  values is not stored twice: every hierarchy property is a sub-property of it, so a roll-up
  walks the hierarchy types (``HIERARCHY``).
* ``skos:inScheme`` and ``skos:topConceptOf`` become the ``scheme`` and ``topConcept``
  properties; concept schemes are not nodes.

**Idempotent.** ``load`` removes labels a node should no longer carry, MERGEs every node on
its key and replaces its properties and labels, MERGEs every relationship, then deletes the
namespace's nodes and relationships that are not in the plan. Re-running gives the same
graph; ``diff`` compares the database with the plan node by node and edge by edge (not only
counts), so a corrupted edge is found.

The warehouse keeps the numbers; the graph keeps the map. No fact rows are loaded.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from rdflib import OWL, RDF, RDFS, SKOS, Graph

from agentic_reporting.data import ontology as onto
from agentic_reporting.data.schema_graph import DEFAULT_METRICS
from agentic_reporting.data.values import DEFAULT_ENTITIES, norm

DEFAULT_NS = "AgenticKG"
BATCH = 1000
QUERY_TIMEOUT_S = 10.0
LIST_SEP = "|"          # list values are one text: Neptune has no list properties
# What a read-only caller of a Neptune graph session needs: its queries also start the idle
# compute, which is StartGraph (compute only; it reads and writes no data).
NEPTUNE_READER_ACTIONS = ("neptune-graph:ReadDataViaQuery", "neptune-graph:StartGraph")
_IDENT = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


def ident(name: str) -> str:
    """A label or relationship type safe to format into Cypher (letters, digits, underscore)."""
    if not _IDENT.match(name):
        raise ValueError(f"not a safe Cypher identifier: {name!r}")
    return name


def rel_type(local: str) -> str:
    """``inProductSubcategory`` → ``IN_PRODUCT_SUBCATEGORY`` (Cypher's convention)."""
    return ident(re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", local).upper())


def local(iri: Any) -> str:
    s = str(iri)
    return s.split("#")[-1] if "#" in s else s.rsplit("/", 1)[-1]


# --- the schema: labels and relationship types, from the TBox -----------------------------

@dataclass(frozen=True)
class GraphSchema:
    labels: dict[str, list[str]]              # class → its labels (class first, then superclasses)
    rel_types: dict[str, tuple[str, str]]     # type → (from label, to label)
    hierarchy: tuple[str, ...]                # relationship types that are skos:broader links
    max_depth: int                            # longest roll-up chain, in hops
    properties: dict[str, list[str]] = field(default_factory=dict)   # label → property keys
    edges: tuple[tuple[str, str, str], ...] = ()                     # (from class, type, to class)
    present: frozenset[str] | None = None     # labels that have nodes in the loaded graph (prompt only)

    def all_labels(self) -> set[str]:
        return {lab for labs in self.labels.values() for lab in labs}

    def hierarchy_pattern(self) -> str:
        return "|".join(self.hierarchy)

    def chains(self) -> list[list[tuple[str, str]]]:
        """Every roll-up path from a leaf class: [(class, type to next), ..., (top class, "")]."""
        up: dict[str, list[tuple[str, str]]] = {}
        for a, t, b in self.edges:
            if t in self.hierarchy:
                up.setdefault(a, []).append((t, b))
        has_child = {b for ups in up.values() for _, b in ups}
        out: list[list[tuple[str, str]]] = []

        def walk(c: str, path: list[tuple[str, str]]) -> None:
            if c not in up:
                out.append([*path, (c, "")])
            for t, b in sorted(up.get(c, [])):
                walk(b, [*path, (c, t)])

        for leaf in sorted(set(up) - has_child):
            walk(leaf, [])
        return out

    def describe(self, present: set[str] | None = None) -> str:
        """The schema as a model sees it. ``present``: only the labels that have nodes."""
        present = present if present is not None else self.present

        def keep(cls: str) -> bool:
            return present is None or cls in present

        lines = ["Node labels (a node also carries every superclass label) and their properties:"]
        for cls, labs in sorted(self.labels.items()):
            if keep(cls):
                lines.append(f"  :{':'.join(labs)}  {{{', '.join(self.properties.get(cls, []))}}}")
        lines.append(f"  (synonyms and derivesFromColumn are one text with '{LIST_SEP}' between items: "
                     f"any(s IN split(m.synonyms, '{LIST_SEP}') WHERE ...))")
        lines.append("Hierarchies, child -> parent (a child has at most one parent per level):")
        for chain in self.chains():
            if all(keep(c) for c, _ in chain):
                lines.append("  " + "".join(f"(:{c})" + (f"-[:{t}]->" if t else "") for c, t in chain))
        lines.append("Other relationships:")
        for a, t, b in sorted(self.edges):
            if t not in self.hierarchy and keep(a) and keep(b):
                lines.append(f"  (:{a})-[:{t}]->(:{b})")
        for t, (a, b) in sorted(self.rel_types.items()):
            if not any(e[1] == t for e in self.edges) and t not in self.hierarchy:
                lines.append(f"  (:{a})-[:{t}]->(:{b})")
        return "\n".join(lines)


VALUE_PROPS = ["iri", "name", "column", "matchKey", "scheme", "topConcept"]
CHUNK_PROPS = ["iri", "id", "name", "source", "contentHash"]
METRIC_PROPS = ["iri", "name", "label", "synonyms", "definition", "expression", "owner", "table", "grain",
                "timeColumn", "derivesFromColumn", "scheme", "topConcept"]
GROUP_PROPS = ["iri", "name", "synonyms", "clarifyingQuestion", "scheme", "topConcept"]


def class_labels(tbox: Graph) -> dict[str, list[str]]:
    """Every OWL class of the ontology → its labels: itself, then its superclasses up to the root."""
    out: dict[str, list[str]] = {}
    for c in tbox.subjects(RDF.type, OWL.Class):
        if not str(c).startswith(str(onto.AR)):
            continue
        chain, node = [], c
        while node is not None and str(node).startswith(str(onto.AR)):
            chain.append(ident(local(node)))
            node = tbox.value(node, RDFS.subClassOf)
        out[chain[0]] = chain
    return out


def build_schema(tbox: Graph | None = None) -> GraphSchema:
    tbox = tbox if tbox is not None else onto.build_tbox()
    labels = class_labels(tbox)
    rels: dict[str, tuple[str, str]] = {}
    hier: list[str] = []
    parent: dict[str, set[str]] = {}
    for p in sorted(tbox.subjects(RDF.type, OWL.ObjectProperty)):
        t = rel_type(local(p))
        rels[t] = (local(tbox.value(p, RDFS.domain)), local(tbox.value(p, RDFS.range)))
        if (p, RDFS.subPropertyOf, SKOS.broader) in tbox:
            hier.append(t)
    rels["NARROWER"] = ("MetricGroup", "Metric")
    # The longest roll-up chain: follow hierarchy properties class to class.
    spec = onto.load_spec()
    for r in spec.relations:
        if r.hierarchical:
            parent.setdefault(spec.column_class[r.child], set()).add(spec.column_class[r.to])

    def depth(c: str, seen: frozenset[str] = frozenset()) -> int:
        if c in seen:
            raise ValueError(f"class hierarchy cycle at {c}")
        return max((1 + depth(p, seen | {c}) for p in parent.get(c, ())), default=0)

    props = {c: VALUE_PROPS for c in labels}
    props.update({"Chunk": CHUNK_PROPS, "Metric": METRIC_PROPS, "MetricGroup": GROUP_PROPS})
    edges = {(spec.column_class[r.child], rel_type(r.prop), spec.column_class[r.to]) for r in spec.relations}
    return GraphSchema(labels, rels, tuple(hier), max((depth(c) for c in labels), default=0) or 1,
                       props, tuple(sorted(edges)))


# --- the plan: RDF → labelled property graph ------------------------------------------------

@dataclass
class Node:
    labels: tuple[str, ...]
    props: dict[str, Any]


@dataclass
class LPG:
    nodes: dict[str, Node]                          # iri → node
    rels: set[tuple[str, str, str]]                 # (type, from iri, to iri)

    def node_counts(self) -> Counter:
        return Counter(lab for n in self.nodes.values() for lab in n.labels)

    def rel_counts(self) -> Counter:
        return Counter(t for t, _, _ in self.rels)


def _str(x: Any) -> str | None:
    return None if x is None else str(x)


def _joined(items: Any) -> str | None:
    """A list value as one text (``a|b``); None when empty. An item holding the separator is refused."""
    vals = sorted(str(x) for x in items)
    for v in vals:
        if LIST_SEP in v:
            raise ValueError(f"{v!r} holds the list separator {LIST_SEP!r}")
    return LIST_SEP.join(vals) or None


def _chunk_props(g: Graph, subject: Any, iri: str) -> dict[str, Any]:
    """A document chunk's properties: its id, title, source and content hash."""
    return {"iri": iri, "id": unquote(iri.rsplit("/", 1)[-1]), "name": _str(g.value(subject, RDFS.label)),
            "source": _str(g.value(subject, onto.AR.source)),
            "contentHash": _str(g.value(subject, onto.AR.contentHash))}


def _metric_props(g: Graph, subject: Any, common: dict[str, Any]) -> dict[str, Any]:
    """A governed metric's properties: its name, label, synonyms and governed fields."""
    return {**common, "name": _str(g.value(subject, onto.AR.metricName)),
            "label": _str(g.value(subject, SKOS.prefLabel)),
            "synonyms": _joined(g.objects(subject, SKOS.altLabel)),
            "definition": _str(g.value(subject, SKOS.definition)),
            "expression": _str(g.value(subject, onto.AR.expression)),
            "owner": _str(g.value(subject, onto.AR.owner)), "table": _str(g.value(subject, onto.AR.table)),
            "grain": _str(g.value(subject, onto.AR.grain)),
            "timeColumn": _str(g.value(subject, onto.AR.timeColumn)),
            "derivesFromColumn": _joined(g.objects(subject, onto.AR.derivesFromColumn))}


def _group_props(g: Graph, subject: Any, common: dict[str, Any]) -> dict[str, Any]:
    """An ambiguous metric word's properties: its name, synonyms and clarifying question."""
    return {**common, "name": _str(g.value(subject, SKOS.prefLabel)),
            "synonyms": _joined(g.objects(subject, SKOS.altLabel)),
            "clarifyingQuestion": _str(g.value(subject, onto.AR.clarifyingQuestion))}


def _value_props(g: Graph, subject: Any, common: dict[str, Any]) -> dict[str, Any]:
    """A business value's properties: its name, column and the value index's match key."""
    return {**common, "name": _str(g.value(subject, SKOS.prefLabel)),
            "column": _str(g.value(subject, onto.AR.column)),
            "matchKey": _str(g.value(subject, SKOS.hiddenLabel))}


def _node_props(g: Graph, subject: Any, class_name: str, scheme_name: dict[Any, str]) -> dict[str, Any]:
    """The set properties of one typed node, by its class."""
    iri = str(subject)
    if class_name == "Chunk":
        props = _chunk_props(g, subject, iri)
    else:
        common = {"iri": iri, "scheme": scheme_name.get(g.value(subject, SKOS.inScheme)),
                  "topConcept": g.value(subject, SKOS.topConceptOf) is not None}
        builder = {"Metric": _metric_props, "MetricGroup": _group_props}.get(class_name, _value_props)
        props = builder(g, subject, common)
    return {key: value for key, value in props.items() if value is not None}


def _typed_nodes(g: Graph, labels: dict[str, list[str]]) -> dict[str, Node]:
    """Every IRI typed with a TBox class, as a node; an IRI with two classes is refused."""
    scheme_name = {s: str(g.value(s, SKOS.prefLabel)) for s in g.subjects(RDF.type, SKOS.ConceptScheme)}
    nodes: dict[str, Node] = {}
    for subject, cls in g.subject_objects(RDF.type):
        class_name = local(cls)
        if not str(cls).startswith(str(onto.AR)) or class_name not in labels:
            continue
        if str(subject) in nodes:
            raise ValueError(f"{subject} has two classes")
        props = _node_props(g, subject, class_name, scheme_name)
        nodes[str(subject)] = Node(tuple(labels[class_name]), props)
    return nodes


def _relationships(g: Graph, tbox: Graph, nodes: dict[str, Node]) -> set[tuple[str, str, str]]:
    """Every object-property triple between typed nodes, plus NARROWER links no hierarchy implies."""
    object_props = set(tbox.subjects(RDF.type, OWL.ObjectProperty))
    hierarchy = {p for p in object_props if (p, RDFS.subPropertyOf, SKOS.broader) in tbox}
    rels: set[tuple[str, str, str]] = set()
    for prop in object_props:
        for start, end in g.subject_objects(prop):
            for endpoint in (start, end):
                if str(endpoint) not in nodes:
                    raise ValueError(f"{local(prop)} links to {endpoint}, which is not a typed node")
            rels.add((rel_type(local(prop)), str(start), str(end)))
    implied = {(str(end), str(start)) for prop in hierarchy for start, end in g.subject_objects(prop)}
    for start, end in g.subject_objects(SKOS.narrower):
        if (str(start), str(end)) not in implied:
            rels.add(("NARROWER", str(start), str(end)))
    return rels


def lpg_from_rdf(g: Graph, tbox: Graph | None = None) -> LPG:
    """Convert an instance + vocabulary RDF graph into nodes and relationships (see module doc)."""
    tbox = tbox if tbox is not None else onto.build_tbox()
    nodes = _typed_nodes(g, class_labels(tbox))
    return LPG(nodes, _relationships(g, tbox, nodes))


def build_lpg(db: str | Path, **paths: Any) -> LPG:
    """The plan for one database: its instance graph plus the SKOS vocabulary (metrics)."""
    g = onto.build_instances(db, **paths)
    g += onto.build_vocabulary(paths.get("entities_path", DEFAULT_ENTITIES),
                               paths.get("metrics_path", DEFAULT_METRICS))
    return lpg_from_rdf(g, onto.build_tbox(paths.get("entities_path", DEFAULT_ENTITIES)))


# --- backends: one openCypher dialect, two servers ------------------------------------------

class GraphError(RuntimeError):
    """The graph server refused or failed a query: syntax, constraint, access, timeout."""

    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code, self.message = code, message


class GraphStopped(GraphError):
    """The server stopped a runaway query: past its timeout, or past the memory it may use."""


class GraphTimeout(GraphStopped):
    """The query ran past its server-side timeout and was stopped."""


class Neo4jBackend:
    """Neo4j 5 through the official driver: the test engine in CI."""

    kind = "neo4j"

    def __init__(self, driver: Any, database: str | None = None) -> None:
        self.driver, self.database = driver, database

    def _error(self, e: Any) -> GraphError:
        code = getattr(e, "code", "") or ""
        text = f"{code}: {getattr(e, 'message', None) or e}"
        return (GraphTimeout if re.search(r"(?i)time[ds]? ?out|terminated", text) else GraphError)(text, code)

    def write(self, query: str, **params: Any) -> list[dict[str, Any]]:
        from neo4j.exceptions import Neo4jError

        try:
            records = self.driver.execute_query(query, params, database_=_db(self.database)).records
        except Neo4jError as e:
            raise self._error(e) from e
        return [dict(r) for r in records]

    def read(self, query: str, **params: Any) -> list[dict[str, Any]]:
        from neo4j import Query, RoutingControl
        from neo4j.exceptions import Neo4jError

        try:
            records, _, _ = self.driver.execute_query(Query(query, timeout=QUERY_TIMEOUT_S), params,
                                                      database_=_db(self.database),
                                                      routing_=RoutingControl.READ)
        except Neo4jError as e:
            raise self._error(e) from e
        return [dict(r) for r in records]

    def read_rows(self, query: str, row_cap: int, timeout_s: float) -> tuple[list[str], list[list[Any]]]:
        """In a read transaction (the server refuses a write there), with a timeout; row_cap + 1 rows."""
        from neo4j import READ_ACCESS, unit_of_work
        from neo4j.exceptions import Neo4jError

        @unit_of_work(timeout=timeout_s)
        def work(tx: Any) -> tuple[list[str], list[list[Any]]]:
            result = tx.run(query)
            records = result.fetch(row_cap + 1)
            keys = list(result.keys())
            result.consume()
            return keys, [list(r.values()) for r in records]

        try:
            with self.driver.session(database=_db(self.database), default_access_mode=READ_ACCESS) as s:
                return s.execute_read(work)
        except Neo4jError as e:
            raise self._error(e) from e

    def merge_node(self, ns: str) -> str:
        return f"MERGE (n:{ns} {{iri: r.iri}})"

    def node(self, ns: str, var: str, ref: str) -> str:
        """A node pattern found by key; ``ref`` holds ``iri`` and ``id`` (the constraint indexes iri)."""
        return f"({var}:{ns} {{iri: {ref}.iri}})"

    def ensure_schema(self, ns: str) -> None:
        """One uniqueness constraint per namespace (``iri``), and lookup indexes for the queries."""
        self.write(f"CREATE CONSTRAINT {ns.lower()}_iri_unique IF NOT EXISTS "
                   f"FOR (n:{ns}) REQUIRE n.iri IS UNIQUE")
        for label, prop in (("BusinessEntity", "name"), ("BusinessEntity", "matchKey"),
                            ("BusinessEntity", "column"), ("Chunk", "id"), ("Metric", "name"),
                            ("MetricGroup", "name")):
            self.write(f"CREATE INDEX kg_{label.lower()}_{prop.lower()} IF NOT EXISTS "
                       f"FOR (n:{label}) ON (n.{prop})")

    def drop_schema(self, ns: str) -> None:
        for name in constraint_names(ns):
            self.write(f"DROP CONSTRAINT {name} IF EXISTS")

    def close(self) -> None:
        self.driver.close()


class NeptuneBackend:
    """Amazon Neptune Analytics, openCypher over the ``ExecuteQuery`` API, signed with IAM.

    Deployed as a graph session (``computeConfiguration.graphSession``): the first query after an
    idle spell starts the compute (seconds), later ones are fast. Neptune asks the client to
    resubmit some queries ("please resubmit the query", seen right after a start); those are
    retried here with a short backoff, the rest raise ``GraphError``.
    """

    kind = "neptune"
    RETRIES = 4

    def __init__(self, graph_id: str, client: Any = None, region: str | None = None) -> None:
        if client is None:
            import boto3

            client = boto3.client("neptune-graph",
                                  region_name=region or os.environ.get("AWS_REGION", "ap-south-1"))
        self.graph_id, self.client = graph_id, client

    def _run(self, query: str, params: dict[str, Any],
             timeout_s: float | None = None) -> list[dict[str, Any]]:
        from botocore.exceptions import ClientError

        kw: dict[str, Any] = {"graphIdentifier": self.graph_id, "queryString": query,
                              "language": "OPEN_CYPHER"}
        if params:
            kw["parameters"] = params
        if timeout_s:
            kw["queryTimeoutMilliseconds"] = max(1, int(timeout_s * 1000))
        for attempt in range(self.RETRIES):
            try:
                resp = self.client.execute_query(**kw)
                return json.loads(resp["payload"].read()).get("results", [])
            except ClientError as e:
                err = e.response.get("Error", {})
                code, msg = err.get("Code", ""), err.get("Message", "")
                if "resubmit" in msg.lower() and attempt < self.RETRIES - 1:
                    time.sleep(0.5 * 2 ** attempt)
                    continue
                low = msg.lower()
                cls = (GraphTimeout if "deadline exceeded" in low or "timeout" in code.lower()
                       else GraphStopped if "out of memory" in low else GraphError)
                raise cls(f"{code}: {msg}", code) from e
        raise GraphError("unreachable")       # pragma: no cover

    def write(self, query: str, **params: Any) -> list[dict[str, Any]]:
        return self._run(query, params)

    def read(self, query: str, **params: Any) -> list[dict[str, Any]]:
        return self._run(query, params, QUERY_TIMEOUT_S)

    def read_rows(self, query: str, row_cap: int, timeout_s: float) -> tuple[list[str], list[list[Any]]]:
        """Columns in RETURN order (the JSON keeps it). Read-only is the caller's IAM policy."""
        rows = self._run(query, {}, timeout_s)
        keys = list(rows[0]) if rows else []
        return keys, [[r.get(k) for k in keys] for r in rows[:row_cap + 1]]

    def merge_node(self, ns: str) -> str:
        return f"MERGE (n:{ns} {{`~id`: r.id}})"

    def node(self, ns: str, var: str, ref: str) -> str:
        """By node id: a direct lookup. A property match has no index here, and two of them in one
        MATCH build every pair of nodes (out of memory on AdventureWorks)."""
        return f"({var}:{ns} {{`~id`: {ref}.id}})"

    def ensure_schema(self, ns: str) -> None:
        """Nothing to create: the node id (``~id`` = namespace/iri) is unique by itself."""

    def drop_schema(self, ns: str) -> None:
        """Nothing to drop."""

    def close(self) -> None:
        """The client holds no connection."""


GraphBackend = Neo4jBackend | NeptuneBackend


def env_config() -> dict[str, str] | None:
    """NEO4J_URI / NEO4J_USER / NEO4J_PASSWORD from the environment, or None if any is unset."""
    keys = ("NEO4J_URI", "NEO4J_USER", "NEO4J_PASSWORD")
    if not all(os.environ.get(k) for k in keys):
        return None
    return {"uri": os.environ["NEO4J_URI"], "user": os.environ["NEO4J_USER"],
            "password": os.environ["NEO4J_PASSWORD"], "database": os.environ.get("NEO4J_DATABASE", "neo4j")}


def env_backend() -> str | None:
    """Which server the environment names: ``neptune`` (NEPTUNE_GRAPH_ID), ``neo4j``, or None."""
    if os.environ.get("NEPTUNE_GRAPH_ID"):
        return "neptune"
    return "neo4j" if env_config() else None


def connect(cfg: dict[str, str] | None = None) -> Any:
    """A Neo4j driver (connectivity checked)."""
    try:
        from neo4j import GraphDatabase
    except ImportError as exc:   # pragma: no cover - exercised only without the extra
        raise ImportError('Neo4j needs the optional extra: pip install -e ".[graphdb]"') from exc
    cfg = cfg or env_config()
    if cfg is None:
        raise RuntimeError("set NEO4J_URI, NEO4J_USER and NEO4J_PASSWORD")
    driver = GraphDatabase.driver(cfg["uri"], auth=(cfg["user"], cfg["password"]))
    driver.verify_connectivity()
    return driver


def connect_backend() -> GraphBackend:
    """The server the environment names: Neptune if NEPTUNE_GRAPH_ID is set, else Neo4j."""
    if os.environ.get("NEPTUNE_GRAPH_ID"):
        return NeptuneBackend(os.environ["NEPTUNE_GRAPH_ID"])
    return Neo4jBackend(connect())


def as_backend(x: Any, database: str | None = None) -> GraphBackend:
    """A backend (anything with ``read_rows``) as is; a bare Neo4j driver wrapped."""
    return x if hasattr(x, "read_rows") else Neo4jBackend(x, database)


def _db(cfg_db: str | None) -> str:
    return cfg_db or os.environ.get("NEO4J_DATABASE", "neo4j")


# --- load, diff, drop -----------------------------------------------------------------------

def constraint_names(ns: str) -> list[str]:
    return [f"{ns.lower()}_iri_unique"]


def _ref(ns: str, iri: str) -> dict[str, str]:
    """A node's keys: its iri (Neo4j) and its id ``<namespace>/<iri>`` (Neptune's ``~id``)."""
    return {"iri": iri, "id": f"{ns}/{iri}"}


def _batches(rows: list[Any]) -> Any:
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


# --- Cypher queries: the twins of the SPARQL helpers in ontology.py --------------------------

@dataclass(frozen=True)
class Attribute:
    """A value a node must link to through one relation: ``hasBusinessType`` → ``Warehouse``."""

    prop: str
    value: str


class CypherKG:
    """Read-only Cypher over one namespace. Each method mirrors a SPARQL helper in ontology.py."""

    def __init__(self, backend: Any, ns: str = DEFAULT_NS, database: str | None = None,
                 schema: GraphSchema | None = None) -> None:
        self.backend, self.ns = as_backend(backend, database), ident(ns)
        self.schema = schema or build_schema()

    def rows(self, query: str, **params: Any) -> list[dict[str, Any]]:
        return self.backend.read(query, **params)

    def _label(self, cls: str) -> str:
        if cls not in self.schema.all_labels():
            raise ValueError(f"unknown class {cls!r}")
        return f"{ident(cls)}:{self.ns}"

    def _type(self, prop: str) -> str:
        t = rel_type(prop)
        if t not in self.schema.rel_types:
            raise ValueError(f"unknown relationship {prop!r}")
        return t

    def members(self, cls: str, ancestor_cls: str, ancestor: str) -> set[str]:
        """Values of ``cls`` that roll up (any depth) to ``ancestor`` (SPARQL ``skos:broader+``)."""
        q = (f"MATCH (x:{self._label(cls)})-[:{self.schema.hierarchy_pattern()}*1..{self.schema.max_depth}]->"
             f"(a:{self._label(ancestor_cls)} {{name: $name}}) RETURN DISTINCT x.name AS v")
        return {r["v"] for r in self.rows(q, name=ancestor)}

    def count_by_parent(self, cls: str, prop: str) -> dict[str, int]:
        q = (f"MATCH (x:{self._label(cls)})-[:{self._type(prop)}]->(p:{self.ns}) "
             f"RETURN p.name AS parent, count(DISTINCT x) AS n")
        return {r["parent"]: r["n"] for r in self.rows(q)}

    def related_under(self, cls: str, prop: str, ancestor_cls: str, ancestor: str) -> set[str]:
        """Values of ``cls`` whose ``prop`` target is ``ancestor`` or rolls up to it."""
        q = (f"MATCH (x:{self._label(cls)})-[:{self._type(prop)}]->(:{self.ns})"
             f"-[:{self.schema.hierarchy_pattern()}*0..{self.schema.max_depth}]->"
             f"(a:{self._label(ancestor_cls)} {{name: $name}}) RETURN DISTINCT x.name AS v")
        return {r["v"] for r in self.rows(q, name=ancestor)}

    def resolve_name(self, phrase: str) -> set[tuple[str, str]]:
        """(column, exact value) for every value whose match key equals the phrase's."""
        q = (f"MATCH (x:BusinessEntity:{self.ns}) WHERE x.matchKey = $key "
             f"RETURN x.column AS c, x.name AS v")
        return {(r["c"], r["v"]) for r in self.rows(q, key=" ".join(norm(phrase)))}

    def ambiguous_names(self) -> set[str]:
        q = (f"MATCH (x:BusinessEntity:{self.ns}) WHERE x.matchKey IS NOT NULL "
             f"WITH x.matchKey AS k, count(DISTINCT x.column) AS c WHERE c > 1 RETURN k")
        return {r["k"] for r in self.rows(q)}

    def resolve_metric(self, phrase: str) -> set[str]:
        """Metric names a word names: directly (label, synonym, name) or through an ambiguous group."""
        q = (f"MATCH (m:Metric:{self.ns}) WHERE toLower(m.label) = $p OR toLower(m.name) = $p "
             f"OR any(s IN split(m.synonyms, '{LIST_SEP}') WHERE toLower(s) = $p) RETURN m.name AS name "
             f"UNION MATCH (g:MetricGroup:{self.ns})-[:NARROWER]->(m:Metric:{self.ns}) "
             f"WHERE toLower(g.name) = $p OR any(s IN split(g.synonyms, '{LIST_SEP}') WHERE toLower(s) = $p) "
             f"RETURN m.name AS name")
        return {r["name"] for r in self.rows(q, p=phrase.lower())}

    def chunks_about(self, cls: str, value: str) -> set[str]:
        """IRIs of the chunks tagged with this value."""
        q = (f"MATCH (c:Chunk:{self.ns})-[:MENTIONS]->(e:{self._label(cls)} {{name: $v}}) "
             f"RETURN DISTINCT c.iri AS c")
        return {r["c"] for r in self.rows(q, v=value)}

    def chunks_under(self, ancestor_cls: str, ancestor: str) -> set[str]:
        """Multi-hop: chunks that mention any value at or below ``ancestor`` in the hierarchy."""
        q = (f"MATCH (c:Chunk:{self.ns})-[:MENTIONS]->(:{self.ns})"
             f"-[:{self.schema.hierarchy_pattern()}*0..{self.schema.max_depth}]->"
             f"(a:{self._label(ancestor_cls)} {{name: $name}}) RETURN DISTINCT c.iri AS c")
        return {r["c"] for r in self.rows(q, name=ancestor)}

    def related_under_with(self, cls: str, prop: str, ancestor_cls: str, ancestor: str,
                           attribute: Attribute) -> set[str]:
        """Multi-hop with two constraints: resellers under a territory group with a business type."""
        q = (f"MATCH (x:{self._label(cls)})-[:{self._type(prop)}]->(:{self.ns})"
             f"-[:{self.schema.hierarchy_pattern()}*0..{self.schema.max_depth}]->"
             f"(a:{self._label(ancestor_cls)} {{name: $name}}) "
             f"MATCH (x)-[:{self._type(attribute.prop)}]->(t:{self.ns} {{name: $attr}}) "
             f"RETURN DISTINCT x.name AS v")
        return {r["v"] for r in self.rows(q, name=ancestor, attr=attribute.value)}

    def counts(self) -> tuple[Counter, Counter]:
        """Nodes per label and relationships per type, counted by Cypher."""
        nodes = Counter({r["l"]: r["n"] for r in self.rows(
            f"MATCH (n:{self.ns}) UNWIND labels(n) AS l WITH l, count(*) AS n WHERE l <> '{self.ns}' "
            f"RETURN l, n")})
        rels = Counter({r["t"]: r["n"] for r in self.rows(
            f"MATCH (:{self.ns})-[r]->(:{self.ns}) RETURN type(r) AS t, count(*) AS n")})
        return nodes, rels


# --- CLI ------------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Load one database's knowledge graph into the graph "
                                             "database (NEPTUNE_GRAPH_ID, or NEO4J_URI/USER/PASSWORD) "
                                             "and check parity.")
    ap.add_argument("--db", required=True, help="the warehouse (SQLite) whose graph to load")
    ap.add_argument("--ns", default=DEFAULT_NS, help="namespace label (default %(default)s)")
    ap.add_argument("--check", action="store_true", help="do not write; exit 1 if the database differs")
    args = ap.parse_args(argv)
    kind = env_backend()
    if kind is None:
        print("set NEPTUNE_GRAPH_ID (Neptune), or NEO4J_URI, NEO4J_USER and NEO4J_PASSWORD "
              "(nothing is read from the repo)")
        return 2
    plan = build_lpg(args.db)
    backend = connect_backend()
    t0 = time.perf_counter()
    try:
        if not args.check:
            print(f"loaded {args.db} into {kind} :{args.ns}: {load(backend, plan, args.ns)}")
        problems = diff(plan, read_graph(backend, args.ns))
        nodes, rels = CypherKG(backend, args.ns).counts()
    finally:
        backend.close()
    print(f"{kind} :{args.ns}: {len(plan.nodes)} nodes, {len(plan.rels)} relationships "
          f"({time.perf_counter() - t0:.1f}s); " + ", ".join(f"{k} {v}" for k, v in sorted(rels.items())))
    if problems:
        print("differs from the plan:\n  " + "\n  ".join(problems))
        return 1
    print("parity: the database equals the plan (every node, label, property and edge)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
