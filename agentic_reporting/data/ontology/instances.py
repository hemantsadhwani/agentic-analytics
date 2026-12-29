"""The ABox (the things themselves): every value of one database, its links and the document chunks."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

from rdflib import RDF, RDFS, SKOS, Graph, Literal, URIRef

from agentic_reporting.core.text import quote_identifier
from agentic_reporting.data.documents import DEFAULT_DOCUMENTS, load_chunks
from agentic_reporting.data.ontology.entity_spec import OntologySpec, load_spec
from agentic_reporting.data.ontology.tbox import build_tbox
from agentic_reporting.data.ontology.terms import (
    AR,
    ID,
    chunk_iri,
    english,
    entity_iri,
    new_graph,
    scheme_iri,
)
from agentic_reporting.data.ontology.vocabulary import build_vocabulary
from agentic_reporting.data.query import connect_ro
from agentic_reporting.data.schema_graph import DEFAULT_METRICS, build_schema_graph
from agentic_reporting.data.values import (
    DEFAULT_ENTITIES,
    MAX_PAIRS,
    ValueIndex,
    _matchable,
    build_value_index,
    norm,
)


def _pairs(conn: Any, idx: Any, child: str, parent: str) -> list[tuple[str, str]]:
    """Value pairs of a declared link: the value index's foreign-key pairs, or the same row."""
    if (child, parent) in idx.pairs:
        return idx.pairs[(child, parent)]
    ct, cc = child.split(".", 1)
    pt, pc = parent.split(".", 1)
    if ct != pt:
        raise ValueError(f"no foreign key from {ct} to {pt} for {child} → {parent}")
    child_column, parent_column = quote_identifier(cc), quote_identifier(pc)
    rows = conn.execute(
        f"SELECT DISTINCT {child_column}, {parent_column} FROM {quote_identifier(ct)} "
        f"WHERE {child_column} IS NOT NULL AND {parent_column} IS NOT NULL "
        f"ORDER BY 1, 2 LIMIT {MAX_PAIRS}").fetchall()
    return [(str(a), str(b)) for a, b in rows]


def _add_values(g: Graph, spec: OntologySpec, index: ValueIndex) -> None:
    """Every value the value index reads, as a concept of its class with its labels and column."""
    no_parent = {spec.column_class[column] for column in spec.column_class} - {
        spec.column_class[relation.child] for relation in spec.relations if relation.hierarchical}
    for column, values in index.values.items():
        class_name = spec.column_class[column]
        scheme = scheme_iri(spec.scheme_of(class_name))
        for value in values:
            node = entity_iri(class_name, value)
            g.add((node, RDF.type, AR[class_name]))
            g.add((node, SKOS.prefLabel, english(value)))
            g.add((node, AR.column, Literal(column)))
            g.add((node, SKOS.inScheme, scheme))
            if class_name in no_parent:
                g.add((node, SKOS.topConceptOf, scheme))
            key = norm(value)
            if _matchable(key):
                g.add((node, SKOS.hiddenLabel, english(" ".join(key))))


def _add_links(g: Graph, spec: OntologySpec, index: ValueIndex, db: str | Path) -> None:
    """The declared hierarchy and relations between values, read from the warehouse."""
    conn = connect_ro(db)
    try:
        for relation in spec.relations:
            if relation.child not in index.values or relation.to not in index.values:
                continue
            child_class = spec.column_class[relation.child]
            parent_class = spec.column_class[relation.to]
            for child_value, parent_value in _pairs(conn, index, relation.child, relation.to):
                child_node = entity_iri(child_class, child_value)
                parent_node = entity_iri(parent_class, parent_value)
                g.add((child_node, AR[relation.prop], parent_node))
                if relation.hierarchical:
                    g.add((child_node, SKOS.broader, parent_node))
                    g.add((parent_node, SKOS.narrower, child_node))
    finally:
        conn.close()


def _mention_iri(spec: OntologySpec, column: str, value: str) -> URIRef:
    """The node a chunk's entity tag points to; a tag on an unknown column gets an ``unknown/`` IRI."""
    class_name = spec.column_class.get(column)
    if class_name:
        return entity_iri(class_name, value)
    return URIRef(f"{ID}unknown/{quote(column, safe='')}/{quote(value, safe='')}")


def _add_chunks(g: Graph, spec: OntologySpec, db: str | Path, documents_path: str | Path) -> None:
    """Every document chunk with its title, source, hash and the entities it mentions."""
    chunks, _ = load_chunks(db, documents_path)
    for chunk in chunks:
        node = chunk_iri(chunk.id)
        g.add((node, RDF.type, AR.Chunk))
        g.add((node, RDFS.label, Literal(chunk.title)))
        g.add((node, AR.source, Literal(chunk.source)))
        g.add((node, AR.contentHash, Literal(chunk.hash)))
        for column, value in chunk.entities.items():
            g.add((node, AR.mentions, _mention_iri(spec, column, value)))


def build_instances(db: str | Path, entities_path: str | Path = DEFAULT_ENTITIES,
                    documents_path: str | Path = DEFAULT_DOCUMENTS,
                    metrics_path: str | Path = DEFAULT_METRICS) -> Graph:
    """The ABox of one database: values, their hierarchy and relations, document chunks."""
    spec = load_spec(entities_path)
    schema = build_schema_graph(db, metrics_path)
    index = build_value_index(db, schema, entities_path)
    g = new_graph()
    _add_values(g, spec, index)
    _add_links(g, spec, index, db)
    _add_chunks(g, spec, db, documents_path)
    return g


def full_graph(db: str | Path | None = None, entities_path: str | Path = DEFAULT_ENTITIES,
               metrics_path: str | Path = DEFAULT_METRICS,
               documents_path: str | Path = DEFAULT_DOCUMENTS) -> Graph:
    """TBox + vocabulary (+ the instances of ``db``): the graph SHACL validates and SPARQL reads."""
    g = new_graph()
    for part in (build_tbox(entities_path), build_vocabulary(entities_path, metrics_path)):
        g += part
    if db is not None:
        g += build_instances(db, entities_path, documents_path, metrics_path)
    return g
