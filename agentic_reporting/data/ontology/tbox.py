"""The TBox (the rules of the graph, in OWL): its classes, their tree, and its properties."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from rdflib import OWL, RDF, RDFS, SKOS, XSD, Graph, Literal, URIRef

from agentic_reporting.data.ontology.entity_spec import ROOT_CLASS, OntologySpec, load_spec
from agentic_reporting.data.ontology.terms import AR, BASE, METRIC_FIELDS, english, new_graph, scheme_iri
from agentic_reporting.data.schema_graph import split_camel
from agentic_reporting.data.values import DEFAULT_ENTITIES

ONTOLOGY_IRI = URIRef(BASE + "ontology")


@dataclass(frozen=True)
class PropertyDeclaration:
    """One OWL property of the TBox: its local name, kind, label and optional domain and range."""

    name: str
    kind: URIRef
    label: str
    domain: URIRef | None = None
    range: URIRef | None = None


def _add_class(g: Graph, name: str, label: str, comment: str, parent: URIRef) -> None:
    """Declare one OWL class with its label, optional comment and parent class."""
    g.add((AR[name], RDF.type, OWL.Class))
    g.add((AR[name], RDFS.label, english(label)))
    if comment:
        g.add((AR[name], RDFS.comment, english(comment)))
    g.add((AR[name], RDFS.subClassOf, parent))


def _add_property(g: Graph, declaration: PropertyDeclaration) -> None:
    """Declare one OWL property with its label and, when given, its domain and range."""
    node = AR[declaration.name]
    g.add((node, RDF.type, declaration.kind))
    g.add((node, RDFS.label, english(declaration.label)))
    if declaration.domain is not None:
        g.add((node, RDFS.domain, declaration.domain))
    if declaration.range is not None:
        g.add((node, RDFS.range, declaration.range))


def _add_ontology_header(g: Graph, digest: str) -> None:
    """The ontology node: label, comment and the entity spec's digest as its version."""
    g.add((ONTOLOGY_IRI, RDF.type, OWL.Ontology))
    g.add((ONTOLOGY_IRI, RDFS.label, english("Agentic analytics ontology")))
    g.add((ONTOLOGY_IRI, RDFS.comment, english(
        "Generated from specs/entities.yaml by agentic_reporting.data.ontology. Do not edit by hand.")))
    g.add((ONTOLOGY_IRI, OWL.versionInfo, Literal(f"entities spec {digest}")))


def _add_spec_classes(g: Graph, spec: OntologySpec) -> None:
    """One OWL class per entity-spec class, with its source columns and concept scheme."""
    for name, declared in spec.classes.items():
        comment = declared["comment"] or ("Values of " + ", ".join(declared["columns"]) + ".")
        parent = AR[declared["subclass_of"]] if declared["subclass_of"] else SKOS.Concept
        _add_class(g, name, declared["label"], comment, parent)
        for column in declared["columns"]:
            g.add((AR[name], AR.sourceColumn, Literal(column)))
        if declared["scheme"]:
            g.add((AR[name], AR.conceptScheme, scheme_iri(name)))


def _add_fixed_classes(g: Graph) -> None:
    """The classes that do not come from the entity spec: metric, metric group, chunk."""
    _add_class(g, "Metric", "governed metric",
               "One agreed definition of a business number (specs/metrics.yaml).", SKOS.Concept)
    _add_class(g, "MetricGroup", "ambiguous metric word",
               "A word that names several governed metrics; the assistant asks which one is meant.",
               SKOS.Concept)
    g.add((AR.Chunk, RDF.type, OWL.Class))
    g.add((AR.Chunk, RDFS.label, english("document chunk")))
    g.add((AR.Chunk, RDFS.comment, english("A retrievable passage (specs/documents.yaml).")))


def _add_relation_properties(g: Graph, spec: OntologySpec) -> None:
    """One object property per declared hierarchy level and relation."""
    for name, summary in sorted(spec.properties().items()):
        range_class = summary["range"]
        if summary["hierarchical"]:
            label = f"in {spec.classes[range_class]['label']}"
        else:
            label = split_camel(name).lower()
        _add_property(g, PropertyDeclaration(name, OWL.ObjectProperty, label,
                                             AR[spec.common_ancestor(summary["domain"])], AR[range_class]))
        if summary["hierarchical"]:
            g.add((AR[name], RDFS.subPropertyOf, SKOS.broader))
        if summary["functional"]:
            g.add((AR[name], RDF.type, OWL.FunctionalProperty))


def _fixed_properties() -> list[PropertyDeclaration]:
    """The properties that do not come from the entity spec: chunks, metrics, annotations."""
    declarations = [
        PropertyDeclaration("mentions", OWL.ObjectProperty, "mentions", AR.Chunk, AR[ROOT_CLASS]),
        PropertyDeclaration("derivesFrom", OWL.ObjectProperty, "derives from", AR.Metric, AR.Metric),
        PropertyDeclaration("column", OWL.DatatypeProperty, "warehouse column", AR[ROOT_CLASS], XSD.string),
    ]
    for field_name, (predicate, kind) in METRIC_FIELDS.items():
        if kind == "string":
            declarations.append(PropertyDeclaration(str(predicate).split("#")[1], OWL.DatatypeProperty,
                                                    field_name.replace("_", " "), AR.Metric, XSD.string))
    declarations += [
        PropertyDeclaration("derivesFromColumn", OWL.DatatypeProperty, "derives from column",
                            AR.Metric, XSD.string),
        PropertyDeclaration("clarifyingQuestion", OWL.DatatypeProperty, "clarifying question",
                            AR.MetricGroup, XSD.string),
        PropertyDeclaration("source", OWL.DatatypeProperty, "document source", AR.Chunk, XSD.string),
        PropertyDeclaration("contentHash", OWL.DatatypeProperty, "content hash (SHA-256)",
                            AR.Chunk, XSD.string),
        PropertyDeclaration("sourceColumn", OWL.AnnotationProperty, "source column"),
        PropertyDeclaration("conceptScheme", OWL.AnnotationProperty, "concept scheme"),
    ]
    return declarations


def build_tbox(entities_path: str | Path = DEFAULT_ENTITIES) -> Graph:
    """The OWL TBox: classes, their subclass tree and every object and datatype property."""
    spec = load_spec(entities_path)
    g = new_graph()
    _add_ontology_header(g, spec.digest)
    _add_spec_classes(g, spec)
    _add_fixed_classes(g)
    _add_relation_properties(g, spec)
    for declaration in _fixed_properties():
        _add_property(g, declaration)
    return g
