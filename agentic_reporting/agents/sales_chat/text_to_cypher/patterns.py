"""Reading a Cypher query without running it: its strings, its node and relationship patterns."""

from __future__ import annotations

import re

MAX_HOPS = 6
STRING_RE = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"", re.S)
NODE_RE = re.compile(r"\(\s*(?:[A-Za-z_]\w*)?\s*(:[^\s{)]*(?:\s*[:|&!%]\s*[^\s{)]*)*)")
REL_RE = re.compile(r"\[\s*(?:[A-Za-z_]\w*)?\s*(:[^\]{*]*)?(\*[^\]{]*)?")


def mask_strings(cypher: str) -> str:
    """String literals blanked (same length), so keywords inside a name never trip the guard."""
    return STRING_RE.sub(lambda m: m.group(0)[0] + " " * (len(m.group(0)) - 2) + m.group(0)[-1], cypher)


def string_literals(cypher: str) -> set[str]:
    out = set()
    for m in STRING_RE.finditer(cypher):
        body = m.group(0)[1:-1]
        out.add(re.sub(r"\\(.)", r"\1", body))
    return out


def _names(expr: str, seps: str) -> list[str]:
    return [p.strip() for p in re.split(f"[{re.escape(seps)}]", expr) if p.strip()]


PATH_NODE = re.compile(r"\(\s*([A-Za-z_]\w*)?\s*((?:\s*:\s*[A-Za-z_]\w*)*)\s*(?:\{[^{}]*\})?\s*\)")
PATH_REL = re.compile(r"\s*(<)?-\s*(?:\[\s*(?:[A-Za-z_]\w*)?\s*(?::\s*([\w|:\s]+?))?\s*"
                      r"(\*\s*\d*\s*(?:\.\.\s*\d*)?)?\s*(?:\{[^{}]*\})?\s*\])?\s*-(>)?\s*")
