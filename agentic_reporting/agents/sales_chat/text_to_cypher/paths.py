"""Rule 5: every hop joins two classes that the schema joins by that relationship."""

from __future__ import annotations

import re

from agentic_reporting.agents.sales_chat.text_to_cypher.patterns import MAX_HOPS, PATH_NODE, PATH_REL, _names
from agentic_reporting.data.graphdb import GraphSchema


def _compatible(a: str, x: str, schema: GraphSchema) -> bool:
    """Label ``a`` in a query can stand for class ``x`` (the same, a superclass, or a subclass)."""
    return a == x or a in schema.labels.get(x, [x]) or x in schema.labels.get(a, [a])


def _edge_set(schema: GraphSchema) -> set[tuple[str, str, str]]:
    edges = set(schema.edges)
    typed = {t for _, t, _ in edges}
    edges |= {(a, t, b) for t, (a, b) in schema.rel_types.items() if t not in typed}
    return edges


def _hops(spec: str | None) -> tuple[int, int]:
    if not spec:
        return 1, 1
    m = re.fullmatch(r"\*\s*(\d*)\s*(?:(\.\.)\s*(\d*))?", spec.strip())
    lo, dots, hi = m.groups() if m else ("", None, "")
    if not dots:
        n = int(lo) if lo else 1
        return (n, n) if lo else (1, MAX_HOPS)
    return (int(lo) if lo else 1), (int(hi) if hi else MAX_HOPS)


def _reachable(a: str, b: str, types: set[str] | None, hops: tuple[int, int], schema: GraphSchema) -> bool:
    """Is there a class path a → b of ``hops`` = (lo, hi) hops over ``types`` (None = any type)?"""
    lo, hi = hops
    edges = [e for e in _edge_set(schema) if types is None or e[1] in types]
    frontier = {a}
    for n in range(hi + 1):
        if n >= lo and any(_compatible(b, c, schema) or _compatible(c, b, schema) for c in frontier):
            return True
        frontier = {y for c in frontier for x, _, y in edges if _compatible(c, x, schema)}
        if not frontier:
            return False
    return False


def path_violations(masked: str, schema: GraphSchema) -> list[str]:
    """Hops whose two end labels the schema never joins by that type: ``(:Reseller)-[:LOCATED_IN]->
    (:SalesTerritoryCountry)`` is refused because LOCATED_IN goes to a StateProvince."""
    nodes = list(PATH_NODE.finditer(masked))
    var_label: dict[str, str] = {}
    for m in nodes:
        labels = _names(m.group(2) or "", ":")
        if m.group(1) and labels:
            var_label.setdefault(m.group(1), labels[0])

    def label(m: re.Match) -> str | None:
        labels = _names(m.group(2) or "", ":")
        return labels[0] if labels else var_label.get(m.group(1) or "")

    known = schema.all_labels()
    out = []
    for left, right in zip(nodes, nodes[1:], strict=False):
        rel = PATH_REL.fullmatch(masked, left.end(), right.start())
        if not rel:
            continue
        a, b = label(left), label(right)
        if not a or not b or a not in known or b not in known:
            continue
        back, types, hops, fwd = rel.group(1), rel.group(2), rel.group(3), rel.group(4)
        tset = set(_names(types, ":|")) if types else None
        span = _hops(hops)
        if back and not fwd:
            a, b = b, a
        ok = _reachable(a, b, tset, span, schema) or (not back and not fwd and
                                                      _reachable(b, a, tset, span, schema))
        if not ok:
            shown = "|".join(sorted(tset)) if tset else ""
            hint = "; ".join(f"{t} goes (:{x})->(:{y})" for x, t, y in sorted(_edge_set(schema))
                             if tset and t in tset)
            out.append(f"no path (:{a})-[:{shown}{hops or ''}]->(:{b}) in the schema"
                       + (f" ({hint})" if hint else ""))
    return out
