"""The vocabulary (in SKOS, a standard for word lists): metrics, their synonyms and ambiguous words."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from rdflib import OWL, RDF, SKOS, Graph, Literal, URIRef

from agentic_reporting.data.ontology.entity_spec import load_spec
from agentic_reporting.data.ontology.terms import (
    AR,
    METRIC_FIELDS,
    english,
    group_iri,
    metric_iri,
    new_graph,
    scheme_iri,
)
from agentic_reporting.data.schema_graph import DEFAULT_METRICS, Metric, load_ambiguous, load_metrics
from agentic_reporting.data.spec_digest import digest
from agentic_reporting.data.values import DEFAULT_ENTITIES


def build_vocabulary(entities_path: str | Path = DEFAULT_ENTITIES,
                     metrics_path: str | Path = DEFAULT_METRICS) -> Graph:
    """The SKOS vocabulary: concept schemes, governed metrics and the ambiguous metric words."""
    spec = load_spec(entities_path)
    g = new_graph()
    for name, declared in spec.classes.items():
        if declared["scheme"]:
            g.add((scheme_iri(name), RDF.type, SKOS.ConceptScheme))
            g.add((scheme_iri(name), SKOS.prefLabel, english(declared["scheme"])))
    metric_scheme = scheme_iri("Metric")
    g.add((metric_scheme, RDF.type, SKOS.ConceptScheme))
    g.add((metric_scheme, SKOS.prefLabel, english("Governed metrics")))
    metrics_data = yaml.safe_load(Path(metrics_path).read_text(encoding="utf-8")) or {}
    g.add((metric_scheme, OWL.versionInfo, Literal(f"metrics spec {digest(metrics_data)}")))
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
        g.add((group, SKOS.prefLabel, english(ambiguous.phrases[0])))
        for phrase in ambiguous.phrases[1:]:
            g.add((group, SKOS.altLabel, english(phrase)))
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
                g.add((node, predicate, english(value)))
            else:
                g.add((node, predicate, Literal(value)))


def _derives_triple(node: URIRef, source: str) -> tuple[URIRef, URIRef, Any]:
    """``metric:x`` becomes ar:derivesFrom the metric; anything else is a source column."""
    if source.startswith("metric:"):
        return (node, AR.derivesFrom, metric_iri(source[len("metric:"):]))
    return (node, AR.derivesFromColumn, Literal(source))
