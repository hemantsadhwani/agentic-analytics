"""Rule 6: the names in the query are the names in the question, on the class they belong to."""

from __future__ import annotations

import re
from typing import Any

from agentic_reporting.agents.sales_chat.text_to_cypher.patterns import (
    PATH_NODE,
    STRING_RE,
    _names,
    mask_strings,
    string_literals,
)
from agentic_reporting.data.graphdb import GraphSchema


def missing_names(cypher: str, names: list[dict[str, Any]]) -> list[str]:
    lits = string_literals(cypher)
    return [n["value"] for n in names if n["value"] not in lits]


_LIT = "(" + STRING_RE.pattern + ")"
NAME_IN_NODE = re.compile(r"\bname\s*:\s*" + _LIT)
NAME_IN_WHERE = re.compile(r"\b([A-Za-z_]\w*)\.name\s*=\s*" + _LIT)


def _unquote(lit: str) -> str:
    return re.sub(r"\\(.)", r"\1", lit[1:-1])


def name_uses(cypher: str) -> list[tuple[str | None, str]]:
    """(class label or None, value) for every name the query filters on: ``{name: '...'}`` in a
    node pattern, or ``x.name = '...'`` where ``x`` is bound to a label."""
    masked = mask_strings(cypher)
    nodes = list(PATH_NODE.finditer(masked))
    var_label: dict[str, str] = {}
    for m in nodes:
        labels = _names(m.group(2) or "", ":")
        if m.group(1) and labels:
            var_label.setdefault(m.group(1), labels[0])
    out: list[tuple[str | None, str]] = []
    for m in nodes:
        labels = _names(m.group(2) or "", ":")
        label = labels[0] if labels else var_label.get(m.group(1) or "")
        for lit in NAME_IN_NODE.finditer(cypher, m.start(), m.end()):
            out.append((label, _unquote(lit.group(1))))
    for lit in NAME_IN_WHERE.finditer(cypher):
        if not any(n.start() <= lit.start() < n.end() for n in nodes):
            out.append((var_label.get(lit.group(1)), _unquote(lit.group(2))))
    return out


def name_violations(cypher: str, names: list[dict[str, Any]], schema: GraphSchema) -> list[str]:
    """A name the question did not contain, or a name bound to the wrong class, is refused:
    the model may not invent a filter value or move it to another class."""
    resolved: dict[str, set[str]] = {}
    for n in names:
        resolved.setdefault(n["value"], set()).update([n["class"], *n.get("also_a", [])])
    out = []
    for label, value in name_uses(cypher):
        if value not in resolved:
            out.append(f"the name {value!r} is not one the question named (resolved: {sorted(resolved)})")
        elif label and label in schema.all_labels() and not any(
                label in schema.labels.get(c, [c]) for c in resolved[value]):
            out.append(f"{value!r} is a {' or '.join(sorted(resolved[value]))}, not a {label}")
    return out


def resolve(question: str, idx: Any, spec: Any) -> list[dict[str, Any]]:
    """The values the value index finds in the question, with their ontology class."""
    out = []
    for m in idx.match(question):
        alts = []
        for a in m.alternatives:
            col = a.split(": ", 1)[-1]
            if col in spec.column_class:
                alts.append(spec.column_class[col])
        out.append({"value": m.value, "class": spec.column_class.get(m.column, "?"), "words": m.phrase,
                    "also_a": alts})
    return out
