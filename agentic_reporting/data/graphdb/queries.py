"""Questions to the graph in Cypher: the twins of the SPARQL helpers in ``data/ontology/queries.py``."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any

from agentic_reporting.data.graphdb.backends import as_backend
from agentic_reporting.data.graphdb.naming import DEFAULT_NS, LIST_SEP, ident, rel_type
from agentic_reporting.data.graphdb.schema import GraphSchema, build_schema
from agentic_reporting.data.values import norm


@dataclass(frozen=True)
class Attribute:
    """A value a node must link to through one relation: ``hasBusinessType`` → ``Warehouse``."""

    prop: str
    value: str


class CypherKG:
    """Read-only Cypher over one namespace. Each method mirrors a SPARQL helper of
    ``data/ontology/queries.py``."""

    def __init__(self, backend: Any, ns: str = DEFAULT_NS, database: str | None = None,
                 schema: GraphSchema | None = None) -> None:
        self.backend, self.ns = as_backend(backend, database), ident(ns)
        self.schema = schema or build_schema()

    def rows(self, query: str, **params: Any) -> list[dict[str, Any]]:
        """Run one read-only query."""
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
        """How many values of ``cls`` each parent has, over the relationship ``prop``."""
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
        """Match keys that are a value of two or more columns ("canada": a region and a country)."""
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
