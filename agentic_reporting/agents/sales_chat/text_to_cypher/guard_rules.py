"""The guard: every rule a query must pass before it reaches the database (rules 1 to 4)."""

from __future__ import annotations

import re

from agentic_reporting.agents.sales_chat.text_to_cypher.paths import path_violations
from agentic_reporting.agents.sales_chat.text_to_cypher.patterns import (
    MAX_HOPS,
    NODE_RE,
    REL_RE,
    mask_strings,
    split_names,
)
from agentic_reporting.data.graphdb import GraphSchema

START = re.compile(r"^\s*(OPTIONAL\s+MATCH|MATCH|WITH|UNWIND|RETURN)\b", re.I)
FORBIDDEN = ("CREATE", "MERGE", "DELETE", "DETACH", "SET", "REMOVE", "DROP", "LOAD", "FOREACH", "CALL",
             "USE", "SHOW", "GRANT", "DENY", "REVOKE", "ALTER", "RENAME", "TERMINATE", "START", "STOP",
             "ENABLE", "DISABLE", "INSERT", "FINISH")
FORBIDDEN_RE = re.compile(r"\b(" + "|".join(FORBIDDEN) + r")\b", re.I)
NAMESPACE_RE = re.compile(r"\b(apoc|dbms|db|gds|genai)\s*\.", re.I)
# ((a)-[:R]->(b))+ or ){2,}: a quantified path pattern with no upper bound (not count(x) + 1)
UNBOUNDED_QPP = re.compile(r"\)\s*\{\s*\d*\s*,\s*\}|\)\)\s*[+*](?=\s*(?:[(<\-,]|$|[A-Za-z]))")


class CypherRefused(ValueError):
    """The Cypher broke a rule; it was not executed."""


_NOT_ALLOWED = ((";", "a semicolon (one statement only)"), ("//", "a comment"), ("/*", "a comment"),
                ("`", "a backtick-quoted name"), ("$", "a parameter ($); write values as literals"))


def _shape_violations(masked: str) -> list[str]:
    """One read-only statement: how it starts, a RETURN, no comment or parameter, no write
    clause, no procedure namespace."""
    out = []
    if not START.match(masked):
        out.append("it must start with MATCH, OPTIONAL MATCH, WITH, UNWIND or RETURN")
    if not re.search(r"\bRETURN\b", masked, re.I):
        out.append("it has no RETURN")
    for bad, why in _NOT_ALLOWED:
        if bad in masked:
            out.append(f"it contains {why}")
    words = sorted({m.group(1).upper() for m in FORBIDDEN_RE.finditer(masked)})
    if words:
        out.append("it uses a write or admin clause: " + ", ".join(words))
    spaces = sorted({m.group(1).lower() for m in NAMESPACE_RE.finditer(masked)})
    if spaces:
        out.append("it calls a procedure or function namespace: " + ", ".join(spaces))
    return out


def _label_violations(masked: str, known_labels: set[str]) -> list[str]:
    """Node patterns use plain, known labels."""
    out = []
    for m in NODE_RE.finditer(masked):
        expr = m.group(1)
        if re.search(r"[|&!%]", expr):
            out.append(f"node label expression {expr.strip()!r}: use plain labels (:A:B)")
            continue
        unknown = [lab for lab in split_names(expr, ":") if lab not in known_labels]
        if unknown:
            out.append(f"unknown label(s) {unknown}; known: {sorted(known_labels)}")
    return out


def _type_violations(types: str, known_types: set[str]) -> list[str]:
    """A relationship pattern's types are plain (TYPE or TYPE1|TYPE2) and known."""
    out = []
    if "!" in types or "&" in types or "%" in types:
        out.append(f"relationship type expression {types.strip()!r}: use TYPE or TYPE1|TYPE2")
    unknown = [t for t in split_names(types, ":|!&%") if t not in known_types]
    if unknown:
        out.append(f"unknown relationship type(s) {unknown}; known: {sorted(known_types)}")
    return out


def _upper_bound(lo: str, dots: str | None, hi: str) -> int | None:
    """The most hops ``*lo..hi`` (or ``*lo``) allows; None when it sets no upper bound."""
    if dots:
        return int(hi) if hi else None
    return int(lo) if lo else None


def _hop_violations(hops: str, schema: GraphSchema) -> list[str]:
    """A variable-length pattern is ``*n`` or ``*min..max`` with an upper bound of at most MAX_HOPS."""
    h = re.fullmatch(r"\*\s*(\d*)\s*(?:(\.\.)\s*(\d*))?\s*", hops)
    if not h:
        return [f"variable-length {hops.strip()!r} is not *n or *min..max"]
    upper = _upper_bound(*h.groups())
    if upper is None or upper > MAX_HOPS:
        return [f"variable-length path {hops.strip()!r} needs an upper bound of at most "
                f"{MAX_HOPS}, e.g. *1..{schema.max_depth}"]
    return []


def _relationship_violations(masked: str, schema: GraphSchema) -> list[str]:
    """Relationship patterns use known types and bounded lengths."""
    known_types = set(schema.rel_types)
    out = []
    for m in REL_RE.finditer(masked):
        types, hops = m.group(1), m.group(2)
        if types:
            out += _type_violations(types, known_types)
        if hops is not None:
            out += _hop_violations(hops, schema)
    return out


def violations(cypher: str, schema: GraphSchema) -> list[str]:
    """Every rule the query breaks (empty = it may run)."""
    masked = mask_strings(cypher.strip())
    out = _shape_violations(masked)
    out += _label_violations(masked, schema.all_labels())
    out += _relationship_violations(masked, schema)
    if UNBOUNDED_QPP.search(masked):
        out.append(f"quantified path pattern without an upper bound (at most {MAX_HOPS})")
    if not out:
        out += path_violations(masked, schema)
    return out


def guard(cypher: str, schema: GraphSchema) -> str:
    """The query, ready to run; ``CypherRefused`` with every broken rule otherwise."""
    bad = violations(cypher, schema)
    if bad:
        raise CypherRefused("; ".join(bad))
    return cypher.strip()
