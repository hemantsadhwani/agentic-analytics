"""The schema of the graph: labels and relationship types, read from the ontology's classes."""

from __future__ import annotations

from dataclasses import dataclass, field

from rdflib import OWL, RDF, RDFS, SKOS, Graph

from agentic_reporting.data import ontology as onto
from agentic_reporting.data.graphdb.naming import LIST_SEP, ident, local, rel_type


@dataclass(frozen=True)
class GraphSchema:
    """What the graph may hold: labels, relationship types, and which class joins which."""
    labels: dict[str, list[str]]              # class → its labels (class first, then superclasses)
    rel_types: dict[str, tuple[str, str]]     # type → (from label, to label)
    hierarchy: tuple[str, ...]                # relationship types that are skos:broader links
    max_depth: int                            # longest roll-up chain, in hops
    properties: dict[str, list[str]] = field(default_factory=dict)   # label → property keys
    edges: tuple[tuple[str, str, str], ...] = ()                     # (from class, type, to class)
    present: frozenset[str] | None = None     # labels that have nodes in the loaded graph (prompt only)

    def all_labels(self) -> set[str]:
        """Every label a node can carry."""
        return {lab for labs in self.labels.values() for lab in labs}

    def hierarchy_pattern(self) -> str:
        """The roll-up relationship types as Cypher writes them: ``A|B``."""
        return "|".join(self.hierarchy)

    def chains(self) -> list[list[tuple[str, str]]]:
        """Every roll-up path from a leaf class: [(class, type to next), ..., (top class, "")]."""
        up: dict[str, list[tuple[str, str]]] = {}
        for a, t, b in self.edges:
            if t in self.hierarchy:
                up.setdefault(a, []).append((t, b))
        has_child = {b for ups in up.values() for _, b in ups}
        out: list[list[tuple[str, str]]] = []

        def walk(c: str, path: list[tuple[str, str]]) -> None:
            if c not in up:
                out.append([*path, (c, "")])
            for t, b in sorted(up.get(c, [])):
                walk(b, [*path, (c, t)])

        for leaf in sorted(set(up) - has_child):
            walk(leaf, [])
        return out

    def describe(self, present: set[str] | None = None) -> str:
        """The schema as a model sees it. ``present``: only the labels that have nodes."""
        present = present if present is not None else self.present

        def keep(cls: str) -> bool:
            return present is None or cls in present

        lines = ["Node labels (a node also carries every superclass label) and their properties:"]
        for cls, labs in sorted(self.labels.items()):
            if keep(cls):
                lines.append(f"  :{':'.join(labs)}  {{{', '.join(self.properties.get(cls, []))}}}")
        lines.append(f"  (synonyms and derivesFromColumn are one text with '{LIST_SEP}' between items: "
                     f"any(s IN split(m.synonyms, '{LIST_SEP}') WHERE ...))")
        lines.append("Hierarchies, child -> parent (a child has at most one parent per level):")
        for chain in self.chains():
            if all(keep(c) for c, _ in chain):
                lines.append("  " + "".join(f"(:{c})" + (f"-[:{t}]->" if t else "") for c, t in chain))
        lines.append("Other relationships:")
        for a, t, b in sorted(self.edges):
            if t not in self.hierarchy and keep(a) and keep(b):
                lines.append(f"  (:{a})-[:{t}]->(:{b})")
        for t, (a, b) in sorted(self.rel_types.items()):
            if not any(e[1] == t for e in self.edges) and t not in self.hierarchy:
                lines.append(f"  (:{a})-[:{t}]->(:{b})")
        return "\n".join(lines)


VALUE_PROPS = ["iri", "name", "column", "matchKey", "scheme", "topConcept"]
CHUNK_PROPS = ["iri", "id", "name", "source", "contentHash"]
METRIC_PROPS = ["iri", "name", "label", "synonyms", "definition", "expression", "owner", "table", "grain",
                "timeColumn", "derivesFromColumn", "scheme", "topConcept"]
GROUP_PROPS = ["iri", "name", "synonyms", "clarifyingQuestion", "scheme", "topConcept"]


def class_labels(tbox: Graph) -> dict[str, list[str]]:
    """Every OWL class of the ontology → its labels: itself, then its superclasses up to the root."""
    out: dict[str, list[str]] = {}
    for c in tbox.subjects(RDF.type, OWL.Class):
        if not str(c).startswith(str(onto.AR)):
            continue
        chain, node = [], c
        while node is not None and str(node).startswith(str(onto.AR)):
            chain.append(ident(local(node)))
            node = tbox.value(node, RDFS.subClassOf)
        out[chain[0]] = chain
    return out


def build_schema(tbox: Graph | None = None) -> GraphSchema:
    """The schema from the ontology's classes and the entity spec."""
    tbox = tbox if tbox is not None else onto.build_tbox()
    labels = class_labels(tbox)
    rels: dict[str, tuple[str, str]] = {}
    hier: list[str] = []
    for p in sorted(tbox.subjects(RDF.type, OWL.ObjectProperty)):
        t = rel_type(local(p))
        rels[t] = (local(tbox.value(p, RDFS.domain)), local(tbox.value(p, RDFS.range)))
        if (p, RDFS.subPropertyOf, SKOS.broader) in tbox:
            hier.append(t)
    rels["NARROWER"] = ("MetricGroup", "Metric")
    spec = onto.load_spec()
    parents: dict[str, set[str]] = {}
    for r in spec.relations:
        if r.hierarchical:
            parents.setdefault(spec.column_class[r.child], set()).add(spec.column_class[r.to])
    max_depth = max((_hops_to_top(c, parents) for c in labels), default=0) or 1
    props = {c: VALUE_PROPS for c in labels}
    props.update({"Chunk": CHUNK_PROPS, "Metric": METRIC_PROPS, "MetricGroup": GROUP_PROPS})
    edges = {(spec.column_class[r.child], rel_type(r.prop), spec.column_class[r.to]) for r in spec.relations}
    return GraphSchema(labels, rels, tuple(hier), max_depth, props, tuple(sorted(edges)))


def _hops_to_top(cls: str, parents: dict[str, set[str]], seen: frozenset[str] = frozenset()) -> int:
    """The longest roll-up chain from this class, in hops from class to class."""
    if cls in seen:
        raise ValueError(f"class hierarchy cycle at {cls}")
    return max((1 + _hops_to_top(p, parents, seen | {cls}) for p in parents.get(cls, ())), default=0)
