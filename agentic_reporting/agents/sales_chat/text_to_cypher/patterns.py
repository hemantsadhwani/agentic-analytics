"""Reading a Cypher query without running it: its strings, its node and relationship patterns."""

from __future__ import annotations

import re

MAX_HOPS = 6             # the longest path a query may follow
STRING_RE = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"", re.S)
# A node pattern's labels, and a relationship pattern's types and hops, however badly written.
NODE_RE = re.compile(r"\(\s*(?:[A-Za-z_]\w*)?\s*(:[^\s{)]*(?:\s*[:|&!%]\s*[^\s{)]*)*)")
REL_RE = re.compile(r"\[\s*(?:[A-Za-z_]\w*)?\s*(:[^\]{*]*)?(\*[^\]{]*)?")
# A well-formed node pattern (variable, labels), and the relationship between two of them
# (arrow left, types, hops, arrow right).
PATH_NODE = re.compile(r"\(\s*([A-Za-z_]\w*)?\s*((?:\s*:\s*[A-Za-z_]\w*)*)\s*(?:\{[^{}]*\})?\s*\)")
PATH_REL = re.compile(r"\s*(<)?-\s*(?:\[\s*(?:[A-Za-z_]\w*)?\s*(?::\s*([\w|:\s]+?))?\s*"
                      r"(\*\s*\d*\s*(?:\.\.\s*\d*)?)?\s*(?:\{[^{}]*\})?\s*\])?\s*-(>)?\s*")


def mask_strings(cypher: str) -> str:
    """String literals blanked (same length), so keywords inside a name never trip the guard."""
    return STRING_RE.sub(lambda m: m.group(0)[0] + " " * (len(m.group(0)) - 2) + m.group(0)[-1], cypher)


def string_literals(cypher: str) -> set[str]:
    """Every string written in the query, without its quotes and escapes."""
    return {unquote(m.group(0)) for m in STRING_RE.finditer(cypher)}


def unquote(literal: str) -> str:
    """A string as written in Cypher, without its quotes and escapes."""
    return re.sub(r"\\(.)", r"\1", literal[1:-1])


def split_names(expr: str, seps: str) -> list[str]:
    """The names in ``:A:B`` or ``A|B``, split at any of ``seps``."""
    return [p.strip() for p in re.split(f"[{re.escape(seps)}]", expr) if p.strip()]


class NodeLabels:
    """The first label of each node pattern in a query. A pattern without one takes the label its
    variable was given first: in ``(r:Reseller) ... (r)`` both are a Reseller."""

    def __init__(self, nodes: list[re.Match[str]]) -> None:
        self.by_variable: dict[str, str] = {}
        for node in nodes:
            labels = split_names(node.group(2) or "", ":")
            if node.group(1) and labels:
                self.by_variable.setdefault(node.group(1), labels[0])

    def of(self, node: re.Match[str]) -> str | None:
        """This pattern's label, or None when the query never says it."""
        labels = split_names(node.group(2) or "", ":")
        return labels[0] if labels else self.by_variable.get(node.group(1) or "")
