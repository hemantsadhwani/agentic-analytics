"""Which version of the specs this is: one short digest for each file (no RDF library needed).

The generated ontology files carry these digests (``owl:versionInfo``).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def digest(data: Any) -> str:
    """Stable across line endings and key order: the parsed YAML, not the bytes."""
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode("utf-8")).hexdigest()[:12]
