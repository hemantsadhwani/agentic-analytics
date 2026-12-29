"""Names in the graph database: the namespace label, safe identifiers, relationship types."""

from __future__ import annotations

import re
from typing import Any

DEFAULT_NS = "AgenticKG"
LIST_SEP = "|"          # list values are one text: Neptune has no list properties
_IDENT = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


def ident(name: str) -> str:
    """A label or relationship type safe to format into Cypher (letters, digits, underscore)."""
    if not _IDENT.match(name):
        raise ValueError(f"not a safe Cypher identifier: {name!r}")
    return name


def rel_type(local: str) -> str:
    """``inProductSubcategory`` → ``IN_PRODUCT_SUBCATEGORY`` (Cypher's convention)."""
    return ident(re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", local).upper())


def local(iri: Any) -> str:
    """The last part of an address: ``…ontology#Product`` → ``Product``."""
    s = str(iri)
    return s.split("#")[-1] if "#" in s else s.rsplit("/", 1)[-1]
