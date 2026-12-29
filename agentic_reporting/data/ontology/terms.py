"""The names of the graph: its namespaces, the address (IRI) of each thing, and the metric fields.

An IRI is a web-style address that names one thing. ``AR`` holds our own classes and properties.
"""

from __future__ import annotations

from urllib.parse import quote

from rdflib import OWL, RDFS, SH, SKOS, XSD, Graph, Literal, Namespace, URIRef

BASE = "https://github.com/hemantsadhwani/agentic-analytics/"
AR = Namespace(BASE + "ontology#")
ARS = Namespace(BASE + "ontology/shapes#")
ID = BASE + "id/"
LANG = "en"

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
