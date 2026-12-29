"""The shapes (in SHACL, a standard for checking a graph): what a valid graph looks like."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from rdflib import RDF, RDFS, SH, SKOS, XSD, Graph, Literal, URIRef

from agentic_reporting.data.ontology.entity_spec import ROOT_CLASS, OntologySpec, Relation, load_spec
from agentic_reporting.data.ontology.terms import AR, ARS, english, new_graph
from agentic_reporting.data.values import DEFAULT_ENTITIES

HASH_PATTERN = "^[0-9a-f]{64}$"


@dataclass(frozen=True)
class PropertyRule:
    """One SHACL property shape: the path it constrains and its optional counts, class, datatype, pattern."""

    name: str
    path: URIRef
    message: str
    min_count: int | None = None
    max_count: int | None = None
    cls: URIRef | None = None
    datatype: URIRef | None = None
    pattern: str | None = None


def _add_node_shape(g: Graph, name: str, target: URIRef, message: str) -> URIRef:
    """Declare one node shape on a target class; return its IRI."""
    shape = ARS[name]
    g.add((shape, RDF.type, SH.NodeShape))
    g.add((shape, SH.targetClass, target))
    g.add((shape, RDFS.comment, english(message)))
    return shape


def _add_property_shape(g: Graph, owner: URIRef, rule: PropertyRule) -> None:
    """Attach one property shape to a node shape, with only the constraints the rule sets."""
    shape = ARS[rule.name]
    g.add((owner, SH.property, shape))
    g.add((shape, RDF.type, SH.PropertyShape))
    g.add((shape, SH.path, rule.path))
    g.add((shape, SH.message, english(rule.message)))
    for predicate, count in ((SH.minCount, rule.min_count), (SH.maxCount, rule.max_count)):
        if count is not None:
            g.add((shape, predicate, Literal(count)))
    for predicate, target in ((SH["class"], rule.cls), (SH.datatype, rule.datatype)):
        if target is not None:
            g.add((shape, predicate, target))
    if rule.pattern is not None:
        g.add((shape, SH.pattern, Literal(rule.pattern)))


def _add_sparql_constraint(g: Graph, owner: URIRef, name: str, message: str, select: str) -> None:
    """Attach one SPARQL constraint (a SELECT that returns the violations) to a node shape."""
    constraint = ARS[name]
    g.add((owner, SH.sparql, constraint))
    g.add((constraint, RDF.type, SH.SPARQLConstraint))
    g.add((constraint, SH.message, english(message)))
    g.add((constraint, SH.select, Literal(select)))


def _add_entity_shape(g: Graph) -> None:
    """The rules every business entity meets: one label, one column, a scheme, unique labels, no cycle."""
    entity = _add_node_shape(g, ROOT_CLASS, AR[ROOT_CLASS],
                             "Every business entity (every value in the graph).")
    for rule in (
        PropertyRule("BusinessEntity-prefLabel", SKOS.prefLabel, "Exactly one English label.",
                     min_count=1, max_count=1, datatype=RDF.langString),
        PropertyRule("BusinessEntity-column", AR.column, "Exactly one warehouse column.",
                     min_count=1, max_count=1, datatype=XSD.string),
        PropertyRule("BusinessEntity-inScheme", SKOS.inScheme, "In a concept scheme.",
                     min_count=1, cls=SKOS.ConceptScheme),
    ):
        _add_property_shape(g, entity, rule)
    _add_sparql_constraint(g, entity, "UniqueLabelPerClass", "Two values of one class share a label.", f"""
SELECT $this ?value WHERE {{
  $this <{SKOS.prefLabel}> ?value ; a ?cls .
  ?cls <{RDFS.subClassOf}>+ <{AR[ROOT_CLASS]}> .
  ?other <{SKOS.prefLabel}> ?value ; a ?cls .
  FILTER (?other != $this)
}}""")
    _add_sparql_constraint(g, entity, "BroaderAcyclic", "The hierarchy has a cycle through this value.",
                           f"SELECT $this WHERE {{ $this <{SKOS.broader}>+ $this }}")


def _relation_rule(spec: OntologySpec, class_name: str, relation: Relation) -> PropertyRule:
    """The property shape of one declared hierarchy level or relation."""
    target_class = spec.column_class[relation.to]
    label = spec.classes[target_class]["label"]
    if relation.hierarchical:
        message = f"Exactly one {label}." if relation.required else f"At most one {label}."
    else:
        message = f"{relation.prop}: a {label}" + (", at most one." if relation.functional else ".")
    return PropertyRule(f"{class_name}-{relation.prop}", AR[relation.prop], message,
                        min_count=1 if relation.required else None,
                        max_count=1 if (relation.functional or relation.hierarchical) else None,
                        cls=AR[target_class])


def _add_relation_shapes(g: Graph, spec: OntologySpec) -> None:
    """One node shape per class that declares relations, one property shape per relation."""
    by_class: dict[str, list[Relation]] = {}
    for relation in spec.relations:
        by_class.setdefault(spec.column_class[relation.child], []).append(relation)
    for class_name, relations in by_class.items():
        shape = _add_node_shape(g, class_name, AR[class_name], f"Every {spec.classes[class_name]['label']}.")
        for relation in relations:
            _add_property_shape(g, shape, _relation_rule(spec, class_name, relation))


def _add_metric_shape(g: Graph) -> None:
    """The rules every governed metric meets."""
    metric = _add_node_shape(g, "Metric", AR.Metric, "Every governed metric.")
    for name, path, datatype in (("prefLabel", SKOS.prefLabel, RDF.langString),
                                 ("definition", SKOS.definition, RDF.langString),
                                 ("metricName", AR.metricName, XSD.string),
                                 ("expression", AR.expression, XSD.string),
                                 ("owner", AR.owner, XSD.string),
                                 ("table", AR.table, XSD.string)):
        _add_property_shape(g, metric, PropertyRule(f"Metric-{name}", path, f"Exactly one {name}.",
                                                    min_count=1, max_count=1, datatype=datatype))
    _add_property_shape(g, metric, PropertyRule("Metric-inScheme", SKOS.inScheme, "In a concept scheme.",
                                                min_count=1, cls=SKOS.ConceptScheme))
    _add_property_shape(g, metric, PropertyRule("Metric-derivesFrom", AR.derivesFrom,
                                                "Derives only from governed metrics.", cls=AR.Metric))
    _add_sparql_constraint(g, metric, "PrefAltDisjoint",
                           "A synonym equals the preferred label (SKOS S13).", f"""
SELECT $this ?value WHERE {{ $this <{SKOS.prefLabel}> ?value ; <{SKOS.altLabel}> ?value }}""")


def _add_group_and_chunk_shapes(g: Graph) -> None:
    """The rules every ambiguous metric word and every document chunk meets."""
    group = _add_node_shape(g, "MetricGroup", AR.MetricGroup, "Every ambiguous metric word.")
    _add_property_shape(g, group, PropertyRule("MetricGroup-prefLabel", SKOS.prefLabel, "Exactly one label.",
                                               min_count=1, max_count=1, datatype=RDF.langString))
    _add_property_shape(g, group, PropertyRule("MetricGroup-narrower", SKOS.narrower,
                                               "Names at least two governed metrics.",
                                               min_count=2, cls=AR.Metric))
    chunk = _add_node_shape(g, "Chunk", AR.Chunk, "Every document chunk.")
    for rule in (
        PropertyRule("Chunk-label", RDFS.label, "Exactly one title.", min_count=1, max_count=1,
                     datatype=XSD.string),
        PropertyRule("Chunk-source", AR.source, "Exactly one source.", min_count=1, max_count=1,
                     datatype=XSD.string),
        PropertyRule("Chunk-contentHash", AR.contentHash, "Exactly one SHA-256 content hash.",
                     min_count=1, max_count=1, datatype=XSD.string, pattern=HASH_PATTERN),
        PropertyRule("Chunk-mentions", AR.mentions, "Every entity tag resolves to a value in the graph.",
                     cls=AR[ROOT_CLASS]),
    ):
        _add_property_shape(g, chunk, rule)


def build_shapes(entities_path: str | Path = DEFAULT_ENTITIES) -> Graph:
    """The SHACL shapes: what a valid graph looks like, from the entity spec plus fixed rules."""
    spec = load_spec(entities_path)
    g = new_graph()
    _add_entity_shape(g)
    _add_relation_shapes(g, spec)
    _add_metric_shape(g)
    _add_group_and_chunk_shapes(g)
    return g
