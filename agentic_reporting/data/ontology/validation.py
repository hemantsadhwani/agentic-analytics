"""Check a graph against the shapes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from rdflib import RDF, SH, Graph

from agentic_reporting.data.ontology.shapes import build_shapes


@dataclass
class Validation:
    """The verdict of one check, with the report behind it."""
    conforms: bool
    results: Graph
    text: str

    def violations(self) -> list[dict[str, Any]]:
        """Each broken rule: where, which shape, and its message."""
        out = []
        for r in self.results.subjects(RDF.type, SH.ValidationResult):
            out.append({k: self.results.value(r, p) for k, p in (
                ("focus", SH.focusNode), ("shape", SH.sourceShape),
                ("component", SH.sourceConstraintComponent), ("constraint", SH.sourceConstraint),
                ("message", SH.resultMessage))})
        return out


def validate(data: Graph, shapes: Graph | None = None) -> Validation:
    """Check a graph against the shapes (by default the ones the specs generate)."""
    import pyshacl

    conforms, results, text = pyshacl.validate(data, shacl_graph=shapes if shapes is not None
                                               else build_shapes(), inference="none")
    return Validation(bool(conforms), results, text)
