"""Questions to the graph in SPARQL, the query language of RDF graphs. ``graphdb`` has the Cypher twins."""

from __future__ import annotations

from typing import Any

from rdflib import SKOS, Graph, Literal

from agentic_reporting.data.ontology.terms import AR, english, entity_iri
from agentic_reporting.data.values import norm


def _rows(g: Graph, query: str, **bind: Any) -> list[tuple[Any, ...]]:
    """The query's rows; ``bind`` fills its variables."""
    return [tuple(row) for row in g.query(query, initBindings=bind)]


ROLLUP = f"""
SELECT DISTINCT ?label WHERE {{
  ?x a ?cls ; <{SKOS.prefLabel}> ?label ; <{SKOS.broader}>+ ?anc .
  ?anc a ?ancCls ; <{SKOS.prefLabel}> ?ancLabel .
}}"""


def members(g: Graph, cls: str, ancestor_cls: str, ancestor: str) -> set[str]:
    """Values of ``cls`` that roll up (``skos:broader``, any depth) to ``ancestor``."""
    return {str(r[0]) for r in _rows(g, ROLLUP, cls=AR[cls], ancCls=AR[ancestor_cls],
                                     ancLabel=english(ancestor))}


COUNT_BY_PARENT = f"""
SELECT ?parentLabel (COUNT(DISTINCT ?x) AS ?n) WHERE {{
  ?x a ?cls ; ?prop ?parent . ?parent <{SKOS.prefLabel}> ?parentLabel .
}} GROUP BY ?parentLabel"""


def count_by_parent(g: Graph, cls: str, prop: str) -> dict[str, int]:
    """How many values of ``cls`` each parent has, over the property ``prop``."""
    return {str(p): int(n) for p, n in _rows(g, COUNT_BY_PARENT, cls=AR[cls], prop=AR[prop])}


RELATED = f"""
SELECT DISTINCT ?label WHERE {{
  ?x a ?cls ; <{SKOS.prefLabel}> ?label ; ?prop ?place .
  ?place <{SKOS.broader}>* ?anc . ?anc a ?ancCls ; <{SKOS.prefLabel}> ?ancLabel .
}}"""


def related_under(g: Graph, cls: str, prop: str, ancestor_cls: str, ancestor: str) -> set[str]:
    """Values of ``cls`` whose ``prop`` target is ``ancestor`` or rolls up to it."""
    return {str(r[0]) for r in _rows(g, RELATED, cls=AR[cls], prop=AR[prop], ancCls=AR[ancestor_cls],
                                     ancLabel=english(ancestor))}


RESOLVE = f"""
SELECT ?column ?value WHERE {{ ?x <{SKOS.hiddenLabel}> ?key ; <{AR.column}> ?column ;
                                  <{SKOS.prefLabel}> ?value . }}"""


def resolve_name(g: Graph, phrase: str) -> set[tuple[str, str]]:
    """(column, exact value) for every value whose match key equals the phrase's."""
    return {(str(c), str(v)) for c, v in _rows(g, RESOLVE, key=english(" ".join(norm(phrase))))}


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
