"""The ontology layer (ADR-0007): the knowledge graph in W3C standards, generated from the specs.

    python -m agentic_reporting.ontology                     # regenerate ontology/*.ttl from specs/
    python -m agentic_reporting.ontology --check             # fail if ontology/*.ttl is stale
    python -m agentic_reporting.ontology --db samples/adventureworks.sqlite   # + instances, SHACL

Needs the optional extra: ``pip install -e ".[ontology]"`` (rdflib, pyshacl). The SQL route never
imports it; the graph route does (``graphdb.py``, ``graph_chat.py``) when ``NEPTUNE_GRAPH_ID`` is set.

**One source of truth.** Every triple comes from ``specs/entities.yaml``, ``specs/metrics.yaml``,
``specs/documents.yaml`` or the warehouse's master data. Nothing is written twice by hand: the
committed ``ontology/*.ttl`` files are generated, and a test fails when they drift from the specs.

* ``ontology/agentic-analytics.ttl`` (OWL): the entity classes and their subclass tree, an object
  property per declared hierarchy level (``ar:inProductSubcategory``, a sub-property of
  ``skos:broader``) and per declared relation (``ar:hasColour``, ``ar:locatedIn``), and the
  datatype properties of metrics, entities and document chunks.
* ``ontology/vocabulary.ttl`` (SKOS): the concept schemes, every governed metric as a
  ``skos:Concept`` (label, synonyms as ``skos:altLabel``, definition, owner, expression), and each
  ambiguous word ("sales") as a broader concept whose ``skos:narrower`` are the metrics it may mean.
* ``ontology/shapes.ttl`` (SHACL): what a valid graph looks like. Generated from the entity spec
  (one parent per value, the parent of the right class, functional relations) plus fixed rules
  (one label per concept, labels unique per class, no hierarchy cycles, every chunk's entity
  tags resolve to a typed node).
* the instance graph (ABox), built from one database and not committed: every value the value
  index reads (``values.py``) becomes a concept of its class, with ``skos:prefLabel`` (the exact
  value), ``skos:hiddenLabel`` (the value index's match key) and ``ar:column``; the declared
  hierarchy and relations come from the warehouse (a foreign key, reused from the value index,
  or the same row); every document chunk with the entities it mentions.

The warehouse keeps the numbers; the graph keeps the map. No fact rows are loaded.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

import yaml

try:
    from rdflib import OWL, RDF, RDFS, SH, SKOS, XSD, Graph, Literal, Namespace, URIRef
except ImportError as exc:   # pragma: no cover - exercised only without the extra
    raise ImportError('the ontology layer needs the optional extra: pip install -e ".[ontology]"') from exc

from agentic_reporting.data import connect_ro
from agentic_reporting.documents import DEFAULT_DOCUMENTS, load_chunks
from agentic_reporting.schema_graph import (
    DEFAULT_METRICS,
    ROOT,
    Metric,
    build_schema_graph,
    load_ambiguous,
    load_metrics,
    split_camel,
)
from agentic_reporting.values import (
    DEFAULT_ENTITIES,
    MAX_PAIRS,
    ValueIndex,
    _matchable,
    _q,
    build_value_index,
    norm,
)

BASE = "https://github.com/hemantsadhwani/agentic-analytics/"
AR = Namespace(BASE + "ontology#")
ARS = Namespace(BASE + "ontology/shapes#")
ID = BASE + "id/"
ONTOLOGY_IRI = URIRef(BASE + "ontology")
ROOT_CLASS = "BusinessEntity"
LANG = "en"
DEFAULT_OUT = ROOT / "ontology"
FILES = {"tbox": "agentic-analytics.ttl", "vocabulary": "vocabulary.ttl", "shapes": "shapes.ttl"}
DEFAULT_INSTANCES = Path(".agentic_reporting") / "kg"
HASH_PATTERN = "^[0-9a-f]{64}$"

# Metric fields (schema_graph.Metric) → RDF. A test fails if Metric gains a field not mapped here.
METRIC_FIELDS: dict[str, tuple[URIRef, str]] = {
    "name": (AR.metricName, "string"),
    "label": (SKOS.prefLabel, "lang"),
    "table": (AR.table, "string"),
    "expression": (AR.expression, "string"),
    "grain": (AR.grain, "string"),
    "time_column": (AR.timeColumn, "string"),
    "derives_from": (AR.derivesFrom, "derives"),        # metric:x → ar:derivesFrom; else column
    "synonyms": (SKOS.altLabel, "lang"),
    "owner": (AR.owner, "string"),
    "unit": (AR.unit, "string"),                         # usd | count | pct, optional
    "description": (SKOS.definition, "lang"),
}


# --- the spec ----------------------------------------------------------------------------

@dataclass(frozen=True)
class Relation:
    prop: str                # local name: inProductSubcategory, hasColour
    child: str               # entity column
    to: str                  # entity column
    functional: bool
    required: bool
    hierarchical: bool       # a broader link (sub-property of skos:broader)


@dataclass
class OntologySpec:
    classes: dict[str, dict[str, Any]]           # name → label, comment, subclass_of, scheme, columns
    column_class: dict[str, str]                 # entity column → class
    relations: list[Relation] = field(default_factory=list)
    digest: str = ""

    def ancestors(self, cls: str) -> list[str]:
        out = [cls]
        while (parent := self.classes[out[-1]]["subclass_of"]) is not None:
            out.append(parent)
        return out

    def scheme_of(self, cls: str) -> str:
        return next(c for c in self.ancestors(cls) if self.classes[c]["scheme"])

    def common_ancestor(self, classes: set[str]) -> str:
        chains = [self.ancestors(c) for c in sorted(classes)]
        return next(c for c in chains[0] if all(c in ch for ch in chains[1:]))

    def properties(self) -> dict[str, dict[str, Any]]:
        """prop → range class, domain classes, functional, hierarchical (one entry per property)."""
        out: dict[str, dict[str, Any]] = {}
        for r in self.relations:
            p = out.setdefault(r.prop, {"range": self.column_class[r.to], "domain": set(),
                                        "functional": True, "hierarchical": r.hierarchical})
            p["domain"].add(self.column_class[r.child])
            p["functional"] = p["functional"] and r.functional
        return out


def _digest(data: Any) -> str:
    """Stable across line endings and key order: the parsed YAML, not the bytes."""
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode("utf-8")).hexdigest()[:12]


def _declared_classes(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The classes listed under ``classes:`` in the entity spec, by name."""
    classes: dict[str, dict[str, Any]] = {}
    for declared in data.get("classes", []):
        classes[declared["name"]] = {"label": declared["label"], "comment": declared.get("comment", ""),
                                     "subclass_of": declared.get("subclass_of"),
                                     "scheme": declared.get("scheme"), "columns": []}
    return classes


def _add_entity_classes(classes: dict[str, dict[str, Any]], entities: list[dict[str, Any]]) -> dict[str, str]:
    """Add each entity column to its class (declaring the class if new); return column → class."""
    column_class: dict[str, str] = {}
    for entity in entities:
        cls = entity.get("class")
        parent = entity.get("subclass_of")
        if not cls:
            raise ValueError(f"entity {entity['column']} has no class")
        if cls not in classes:
            classes[cls] = {"label": entity["label"], "comment": "", "subclass_of": parent,
                            "scheme": None, "columns": []}
        elif parent and classes[cls]["subclass_of"] != parent:
            raise ValueError(f"class {cls} declared under {classes[cls]['subclass_of']} and {parent}")
        classes[cls]["columns"].append(entity["column"])
        column_class[entity["column"]] = cls
    return column_class


def _check_class_tree(classes: dict[str, dict[str, Any]]) -> None:
    """Raise unless the classes form one tree under the root class: known parents, no cycle."""
    roots = [name for name, declared in classes.items() if declared["subclass_of"] is None]
    if roots != [ROOT_CLASS]:
        raise ValueError(f"exactly one root class {ROOT_CLASS!r} expected, got {roots}")
    for name, declared in classes.items():
        seen = {name}
        parent = declared["subclass_of"]
        while parent is not None:
            if parent not in classes:
                raise ValueError(f"class {name}: unknown parent class {parent!r}")
            if parent in seen:
                raise ValueError(f"class hierarchy has a cycle at {parent}")
            seen.add(parent)
            parent = classes[parent]["subclass_of"]


def _entity_relations(entity: dict[str, Any], column_class: dict[str, str]) -> list[Relation]:
    """The broader link and the relations one entity declares, each to a known entity column."""
    column = entity["column"]
    if not entity.get("broader") and "broader_required" in entity:
        raise ValueError(f"{column}: broader_required without broader")
    relations = []
    if entity.get("broader"):
        broader = entity["broader"]
        relations.append(Relation(f"in{column_class.get(broader, '?')}", column, broader, True,
                                  bool(entity.get("broader_required", True)), True))
    for declared in entity.get("relations", []):
        relations.append(Relation(declared["property"], column, declared["to"],
                                  bool(declared.get("functional", False)), False, False))
    for relation in relations:
        if relation.to not in column_class:
            raise ValueError(f"{column}: {relation.to} is not an entity column")
    return relations


def _check_schemes_and_properties(spec: OntologySpec) -> None:
    """Raise unless every class has a concept scheme and every property one range and one kind."""
    for cls in spec.column_class.values():
        if not any(spec.classes[ancestor]["scheme"] for ancestor in spec.ancestors(cls)):
            raise ValueError(f"class {cls}: no concept scheme on it or any parent class")
    for prop, summary in spec.properties().items():
        same_prop = [relation for relation in spec.relations if relation.prop == prop]
        ranges = {spec.column_class[relation.to] for relation in same_prop}
        if len(ranges) > 1:
            raise ValueError(f"property {prop} points to several classes: {sorted(ranges)}")
        if summary["hierarchical"] != all(relation.hierarchical for relation in same_prop):
            raise ValueError(f"property {prop} is both a hierarchy and a relation")


def load_spec(path: str | Path = DEFAULT_ENTITIES) -> OntologySpec:
    """The entity spec as classes, column → class and relations; raises on an inconsistent spec."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    classes = _declared_classes(data)
    entities = data.get("entities", [])
    column_class = _add_entity_classes(classes, entities)
    _check_class_tree(classes)
    spec = OntologySpec(classes, column_class, digest=_digest(data))
    for entity in entities:
        spec.relations.extend(_entity_relations(entity, column_class))
    _check_schemes_and_properties(spec)
    return spec


def entity_iri(cls: str, value: str) -> URIRef:
    """Injective: two different values never share an IRI (``quote`` keeps every character)."""
    return URIRef(f"{ID}{cls}/{quote(value, safe='')}")


def scheme_iri(name: str) -> URIRef:
    return URIRef(f"{ID}scheme/{name}")


def metric_iri(name: str) -> URIRef:
    return URIRef(f"{ID}metric/{name}")


def group_iri(phrase: str) -> URIRef:
    return URIRef(f"{ID}metric-group/{quote(phrase.replace(' ', '-'), safe='')}")


def chunk_iri(chunk_id: str) -> URIRef:
    return URIRef(f"{ID}chunk/{quote(chunk_id, safe='')}")


def _graph() -> Graph:
    g = Graph()
    for prefix, ns in (("ar", AR), ("ars", ARS), ("skos", SKOS), ("owl", OWL), ("sh", SH),
                       ("xsd", XSD), ("rdfs", RDFS)):
        g.bind(prefix, ns)
    return g


def _en(text: str) -> Literal:
    return Literal(text, lang=LANG)


# --- TBox (OWL) --------------------------------------------------------------------------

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
    g.add((AR[name], RDFS.label, _en(label)))
    if comment:
        g.add((AR[name], RDFS.comment, _en(comment)))
    g.add((AR[name], RDFS.subClassOf, parent))


def _add_property(g: Graph, declaration: PropertyDeclaration) -> None:
    """Declare one OWL property with its label and, when given, its domain and range."""
    node = AR[declaration.name]
    g.add((node, RDF.type, declaration.kind))
    g.add((node, RDFS.label, _en(declaration.label)))
    if declaration.domain is not None:
        g.add((node, RDFS.domain, declaration.domain))
    if declaration.range is not None:
        g.add((node, RDFS.range, declaration.range))


def _add_ontology_header(g: Graph, digest: str) -> None:
    """The ontology node: label, comment and the entity spec's digest as its version."""
    g.add((ONTOLOGY_IRI, RDF.type, OWL.Ontology))
    g.add((ONTOLOGY_IRI, RDFS.label, _en("Agentic analytics ontology")))
    g.add((ONTOLOGY_IRI, RDFS.comment, _en(
        "Generated from specs/entities.yaml by agentic_reporting.ontology. Do not edit by hand.")))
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
    g.add((AR.Chunk, RDFS.label, _en("document chunk")))
    g.add((AR.Chunk, RDFS.comment, _en("A retrievable passage (specs/documents.yaml).")))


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
    g = _graph()
    _add_ontology_header(g, spec.digest)
    _add_spec_classes(g, spec)
    _add_fixed_classes(g)
    _add_relation_properties(g, spec)
    for declaration in _fixed_properties():
        _add_property(g, declaration)
    return g


# --- SKOS vocabulary ---------------------------------------------------------------------

def build_vocabulary(entities_path: str | Path = DEFAULT_ENTITIES,
                     metrics_path: str | Path = DEFAULT_METRICS) -> Graph:
    """The SKOS vocabulary: concept schemes, governed metrics and the ambiguous metric words."""
    spec = load_spec(entities_path)
    g = _graph()
    for name, declared in spec.classes.items():
        if declared["scheme"]:
            g.add((scheme_iri(name), RDF.type, SKOS.ConceptScheme))
            g.add((scheme_iri(name), SKOS.prefLabel, _en(declared["scheme"])))
    metric_scheme = scheme_iri("Metric")
    g.add((metric_scheme, RDF.type, SKOS.ConceptScheme))
    g.add((metric_scheme, SKOS.prefLabel, _en("Governed metrics")))
    metrics_data = yaml.safe_load(Path(metrics_path).read_text(encoding="utf-8")) or {}
    g.add((metric_scheme, OWL.versionInfo, Literal(f"metrics spec {_digest(metrics_data)}")))
    grouped = _add_metric_groups(g, metrics_path, metric_scheme)
    for metric in load_metrics(metrics_path):
        node = metric_iri(metric.name)
        g.add((node, RDF.type, AR.Metric))
        g.add((node, SKOS.inScheme, metric_scheme))
        if metric.name not in grouped:
            g.add((node, SKOS.topConceptOf, metric_scheme))
        _add_metric_fields(g, node, metric)
    return g


def _add_metric_groups(g: Graph, metrics_path: str | Path, metric_scheme: URIRef) -> set[str]:
    """One concept per ambiguous metric word, narrower to its metrics; return the grouped metric names."""
    grouped: set[str] = set()
    for ambiguous in load_ambiguous(metrics_path):
        group = group_iri(ambiguous.phrases[0])
        g.add((group, RDF.type, AR.MetricGroup))
        g.add((group, SKOS.prefLabel, _en(ambiguous.phrases[0])))
        for phrase in ambiguous.phrases[1:]:
            g.add((group, SKOS.altLabel, _en(phrase)))
        g.add((group, AR.clarifyingQuestion, Literal(ambiguous.ask)))
        g.add((group, SKOS.inScheme, metric_scheme))
        g.add((group, SKOS.topConceptOf, metric_scheme))
        for option in ambiguous.options:
            g.add((group, SKOS.narrower, metric_iri(option)))
            g.add((metric_iri(option), SKOS.broader, group))
            grouped.add(option)
    return grouped


def _add_metric_fields(g: Graph, node: URIRef, metric: Metric) -> None:
    """Every set field of one metric as a triple, mapped by METRIC_FIELDS."""
    for field_name, (predicate, kind) in METRIC_FIELDS.items():
        raw = getattr(metric, field_name)
        for value in (raw if isinstance(raw, list) else [raw]):
            if value is None:
                continue
            if kind == "derives":
                g.add(_derives_triple(node, value))
            elif kind == "lang":
                g.add((node, predicate, _en(value)))
            else:
                g.add((node, predicate, Literal(value)))


def _derives_triple(node: URIRef, source: str) -> tuple[URIRef, URIRef, Any]:
    """``metric:x`` becomes ar:derivesFrom the metric; anything else is a source column."""
    if source.startswith("metric:"):
        return (node, AR.derivesFrom, metric_iri(source[len("metric:"):]))
    return (node, AR.derivesFromColumn, Literal(source))


# --- SHACL shapes ------------------------------------------------------------------------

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
    g.add((shape, RDFS.comment, _en(message)))
    return shape


def _add_property_shape(g: Graph, owner: URIRef, rule: PropertyRule) -> None:
    """Attach one property shape to a node shape, with only the constraints the rule sets."""
    shape = ARS[rule.name]
    g.add((owner, SH.property, shape))
    g.add((shape, RDF.type, SH.PropertyShape))
    g.add((shape, SH.path, rule.path))
    g.add((shape, SH.message, _en(rule.message)))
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
    g.add((constraint, SH.message, _en(message)))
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
    g = _graph()
    _add_entity_shape(g)
    _add_relation_shapes(g, spec)
    _add_metric_shape(g)
    _add_group_and_chunk_shapes(g)
    return g


# --- ABox (instances) --------------------------------------------------------------------

def _pairs(conn: Any, idx: Any, child: str, parent: str) -> list[tuple[str, str]]:
    """Value pairs of a declared link: the value index's foreign-key pairs, or the same row."""
    if (child, parent) in idx.pairs:
        return idx.pairs[(child, parent)]
    ct, cc = child.split(".", 1)
    pt, pc = parent.split(".", 1)
    if ct != pt:
        raise ValueError(f"no foreign key from {ct} to {pt} for {child} → {parent}")
    rows = conn.execute(
        f"SELECT DISTINCT {_q(cc)}, {_q(pc)} FROM {_q(ct)} WHERE {_q(cc)} IS NOT NULL "
        f"AND {_q(pc)} IS NOT NULL ORDER BY 1, 2 LIMIT {MAX_PAIRS}").fetchall()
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
            g.add((node, SKOS.prefLabel, _en(value)))
            g.add((node, AR.column, Literal(column)))
            g.add((node, SKOS.inScheme, scheme))
            if class_name in no_parent:
                g.add((node, SKOS.topConceptOf, scheme))
            key = norm(value)
            if _matchable(key):
                g.add((node, SKOS.hiddenLabel, _en(" ".join(key))))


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
    g = _graph()
    _add_values(g, spec, index)
    _add_links(g, spec, index, db)
    _add_chunks(g, spec, db, documents_path)
    return g


def full_graph(db: str | Path | None = None, entities_path: str | Path = DEFAULT_ENTITIES,
               metrics_path: str | Path = DEFAULT_METRICS,
               documents_path: str | Path = DEFAULT_DOCUMENTS) -> Graph:
    """TBox + vocabulary (+ the instances of ``db``): the graph SHACL validates and SPARQL reads."""
    g = _graph()
    for part in (build_tbox(entities_path), build_vocabulary(entities_path, metrics_path)):
        g += part
    if db is not None:
        g += build_instances(db, entities_path, documents_path, metrics_path)
    return g


# --- validation and queries --------------------------------------------------------------

@dataclass
class Validation:
    conforms: bool
    results: Graph
    text: str

    def violations(self) -> list[dict[str, Any]]:
        out = []
        for r in self.results.subjects(RDF.type, SH.ValidationResult):
            out.append({k: self.results.value(r, p) for k, p in (
                ("focus", SH.focusNode), ("shape", SH.sourceShape),
                ("component", SH.sourceConstraintComponent), ("constraint", SH.sourceConstraint),
                ("message", SH.resultMessage))})
        return out


def validate(data: Graph, shapes: Graph | None = None) -> Validation:
    import pyshacl

    conforms, results, text = pyshacl.validate(data, shacl_graph=shapes if shapes is not None
                                               else build_shapes(), inference="none")
    return Validation(bool(conforms), results, text)


def _rows(g: Graph, query: str, **bind: Any) -> list[tuple[Any, ...]]:
    return [tuple(row) for row in g.query(query, initBindings=bind)]


ROLLUP = f"""
SELECT DISTINCT ?label WHERE {{
  ?x a ?cls ; <{SKOS.prefLabel}> ?label ; <{SKOS.broader}>+ ?anc .
  ?anc a ?ancCls ; <{SKOS.prefLabel}> ?ancLabel .
}}"""


def members(g: Graph, cls: str, ancestor_cls: str, ancestor: str) -> set[str]:
    """Values of ``cls`` that roll up (``skos:broader``, any depth) to ``ancestor``."""
    return {str(r[0]) for r in _rows(g, ROLLUP, cls=AR[cls], ancCls=AR[ancestor_cls],
                                     ancLabel=_en(ancestor))}


COUNT_BY_PARENT = f"""
SELECT ?parentLabel (COUNT(DISTINCT ?x) AS ?n) WHERE {{
  ?x a ?cls ; ?prop ?parent . ?parent <{SKOS.prefLabel}> ?parentLabel .
}} GROUP BY ?parentLabel"""


def count_by_parent(g: Graph, cls: str, prop: str) -> dict[str, int]:
    return {str(p): int(n) for p, n in _rows(g, COUNT_BY_PARENT, cls=AR[cls], prop=AR[prop])}


RELATED = f"""
SELECT DISTINCT ?label WHERE {{
  ?x a ?cls ; <{SKOS.prefLabel}> ?label ; ?prop ?place .
  ?place <{SKOS.broader}>* ?anc . ?anc a ?ancCls ; <{SKOS.prefLabel}> ?ancLabel .
}}"""


def related_under(g: Graph, cls: str, prop: str, ancestor_cls: str, ancestor: str) -> set[str]:
    """Values of ``cls`` whose ``prop`` target is ``ancestor`` or rolls up to it."""
    return {str(r[0]) for r in _rows(g, RELATED, cls=AR[cls], prop=AR[prop], ancCls=AR[ancestor_cls],
                                     ancLabel=_en(ancestor))}


RESOLVE = f"""
SELECT ?column ?value WHERE {{ ?x <{SKOS.hiddenLabel}> ?key ; <{AR.column}> ?column ;
                                  <{SKOS.prefLabel}> ?value . }}"""


def resolve_name(g: Graph, phrase: str) -> set[tuple[str, str]]:
    """(column, exact value) for every value whose match key equals the phrase's."""
    return {(str(c), str(v)) for c, v in _rows(g, RESOLVE, key=_en(" ".join(norm(phrase))))}


AMBIGUOUS = f"""
SELECT ?key WHERE {{ ?x <{SKOS.hiddenLabel}> ?key ; <{AR.column}> ?column . }}
GROUP BY ?key HAVING (COUNT(DISTINCT ?column) > 1)"""


def ambiguous_names(g: Graph) -> set[str]:
    """Match keys that are a value of two or more columns ("canada": a region and a country)."""
    return {str(r[0]) for r in _rows(g, AMBIGUOUS)}


RESOLVE_METRIC = f"""
SELECT DISTINCT ?name WHERE {{
  {{ ?m a <{AR.Metric}> ; <{SKOS.altLabel}>|<{SKOS.prefLabel}>|<{AR.metricName}> ?l . }}
  UNION
  {{ ?grp a <{AR.MetricGroup}> ; <{SKOS.altLabel}>|<{SKOS.prefLabel}> ?l ; <{SKOS.narrower}> ?m . }}
  ?m <{AR.metricName}> ?name .
  FILTER (lcase(str(?l)) = ?phrase)
}}"""


def resolve_metric(g: Graph, phrase: str) -> set[str]:
    """Metric names a word names: directly (label, synonym) or through an ambiguous group."""
    return {str(r[0]) for r in _rows(g, RESOLVE_METRIC, phrase=Literal(phrase.lower()))}


CHUNKS_ABOUT = f"""
SELECT DISTINCT ?c WHERE {{ ?c a <{AR.Chunk}> ; <{AR.mentions}> ?e . }}"""


def chunks_about(g: Graph, cls: str, value: str) -> set[str]:
    """IRIs of the chunks tagged with this value."""
    return {str(r[0]) for r in _rows(g, CHUNKS_ABOUT, e=entity_iri(cls, value))}


# --- files and CLI -----------------------------------------------------------------------

def generated(entities_path: str | Path = DEFAULT_ENTITIES,
              metrics_path: str | Path = DEFAULT_METRICS) -> dict[str, Graph]:
    return {"tbox": build_tbox(entities_path),
            "vocabulary": build_vocabulary(entities_path, metrics_path),
            "shapes": build_shapes(entities_path)}


def write_ttl(g: Graph, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(g.serialize(format="turtle"))
    return path


def read_ttl(path: str | Path) -> Graph:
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


def _fmt(s: dict[str, int]) -> str:
    return ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in s.items() if v)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate the ontology (OWL, SKOS, SHACL) from the specs; "
                                             "optionally build and validate one database's instances.")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="folder of the committed .ttl files")
    ap.add_argument("--check", action="store_true", help="do not write; exit 1 if the files are stale")
    ap.add_argument("--db", help="also build this database's instance graph and validate it with SHACL")
    ap.add_argument("--instances", default=None, help="where to write the instance graph (.ttl)")
    args = ap.parse_args(argv)
    if args.check:
        bad = stale(args.out)
        if bad:
            print("stale (run python -m agentic_reporting.ontology): " + ", ".join(bad))
            return 1
        print(f"{args.out}: up to date with specs/")
    else:
        for key, g in generated().items():
            path = write_ttl(g, Path(args.out) / FILES[key])
            print(f"wrote {path}: {_fmt(stats(g))}")
    if args.db:
        abox = build_instances(args.db)
        out = Path(args.instances or DEFAULT_INSTANCES / f"{Path(args.db).stem}.ttl")
        write_ttl(abox, out)
        print(f"wrote {out}: {_fmt(stats(abox))}")
        data = full_graph(args.db)
        v = validate(data)
        print(f"SHACL over {len(data)} triples: " + ("conforms" if v.conforms else
                                                      f"{len(v.violations())} violations"))
        if not v.conforms:
            print(v.text)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
