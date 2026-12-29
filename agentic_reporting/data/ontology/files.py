"""The committed ``ontology/*.ttl`` files (Turtle: a graph as text): write, read, find the stale ones."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rdflib import OWL, RDF, RDFS, SH, SKOS, Graph

from agentic_reporting.data.ontology.shapes import build_shapes
from agentic_reporting.data.ontology.tbox import build_tbox
from agentic_reporting.data.ontology.terms import AR
from agentic_reporting.data.ontology.vocabulary import build_vocabulary
from agentic_reporting.data.schema_graph import DEFAULT_METRICS, ROOT
from agentic_reporting.data.values import DEFAULT_ENTITIES

DEFAULT_OUT = ROOT / "ontology"
FILES = {"tbox": "agentic-analytics.ttl", "vocabulary": "vocabulary.ttl", "shapes": "shapes.ttl"}


def generated(entities_path: str | Path = DEFAULT_ENTITIES,
              metrics_path: str | Path = DEFAULT_METRICS) -> dict[str, Graph]:
    """The three committed graphs, built now from the specs."""
    return {"tbox": build_tbox(entities_path),
            "vocabulary": build_vocabulary(entities_path, metrics_path),
            "shapes": build_shapes(entities_path)}


def write_ttl(g: Graph, path: str | Path) -> Path:
    """Write a graph as Turtle; return where it went."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(g.serialize(format="turtle"))
    return path


def read_ttl(path: str | Path) -> Graph:
    """Read a Turtle file back as a graph."""
    return Graph().parse(Path(path), format="turtle")


def stale(out: str | Path = DEFAULT_OUT, **paths: Any) -> list[str]:
    """Committed files that differ from what the specs generate (no blank nodes: set equality)."""
    bad = []
    for key, g in generated(**paths).items():
        p = Path(out) / FILES[key]
        if not p.is_file() or set(read_ttl(p)) != set(g):
            bad.append(str(p))
    return bad


def stats(g: Graph) -> dict[str, int]:
    """What is in a graph, counted by kind."""
    def n(q: str) -> int:
        return int(next(iter(g.query(q)))[0])

    return {
        "triples": len(g),
        "classes": len(set(g.subjects(RDF.type, OWL.Class))),
        "object_properties": len(set(g.subjects(RDF.type, OWL.ObjectProperty))),
        "datatype_properties": len(set(g.subjects(RDF.type, OWL.DatatypeProperty))),
        "concept_schemes": len(set(g.subjects(RDF.type, SKOS.ConceptScheme))),
        "concepts": n(f"SELECT (COUNT(DISTINCT ?x) AS ?n) WHERE {{ ?x a/<{RDFS.subClassOf}>* "
                      f"<{SKOS.Concept}> . FILTER NOT EXISTS {{ ?x a <{OWL.Class}> }} }}"),
        "broader_links": len(set(g.subject_objects(SKOS.broader))),
        "alt_labels": len(set(g.subject_objects(SKOS.altLabel))),
        "chunks": len(set(g.subjects(RDF.type, AR.Chunk))),
        "node_shapes": len(set(g.subjects(RDF.type, SH.NodeShape))),
        "property_shapes": len(set(g.subjects(RDF.type, SH.PropertyShape))),
        "sparql_constraints": len(set(g.subjects(RDF.type, SH.SPARQLConstraint))),
    }
