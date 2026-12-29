"""The plan: the RDF graph as nodes and relationships, before anything is written to a server."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from rdflib import OWL, RDF, RDFS, SKOS, Graph

from agentic_reporting.data import ontology as onto
from agentic_reporting.data.graphdb.naming import LIST_SEP, local, rel_type
from agentic_reporting.data.graphdb.schema import class_labels
from agentic_reporting.data.schema_graph import DEFAULT_METRICS
from agentic_reporting.data.values import DEFAULT_ENTITIES


@dataclass
class Node:
    """One node: its labels, most specific first, and its properties."""
    labels: tuple[str, ...]
    props: dict[str, Any]


@dataclass
class LPG:
    """A labelled property graph: nodes by address, and typed relationships."""
    nodes: dict[str, Node]                          # iri → node
    rels: set[tuple[str, str, str]]                 # (type, from iri, to iri)

    def node_counts(self) -> Counter:
        """How many nodes carry each label."""
        return Counter(lab for n in self.nodes.values() for lab in n.labels)

    def rel_counts(self) -> Counter:
        """How many relationships of each type."""
        return Counter(t for t, _, _ in self.rels)


def _str(x: Any) -> str | None:
    """An RDF value as plain text; None stays None."""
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
