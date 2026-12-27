"""Which version of the specs this is: one short digest for each file (no RDF library needed).

The generated ontology files carry the same digests (``owl:versionInfo``), so an answer that records
``ontology_version()`` can be matched to the ontology in Git (ADR-0046).
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from typing import Any

import yaml


def digest(data: Any) -> str:
    """Stable across line endings and key order: the parsed YAML, not the bytes."""
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode("utf-8")).hexdigest()[:12]


@lru_cache(maxsize=1)
def ontology_version() -> str:
    """"entities e551fbacd1c6, metrics 064d825a809e". Read once: the specs change only with a release."""
    from agentic_reporting.schema_graph import DEFAULT_METRICS
    from agentic_reporting.values import DEFAULT_ENTITIES
    files = (("entities", DEFAULT_ENTITIES), ("metrics", DEFAULT_METRICS))
    return ", ".join(f"{name} {digest(yaml.safe_load(path.read_text(encoding='utf-8')))}"
                     for name, path in files)
