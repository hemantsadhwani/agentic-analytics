"""The one version of the data a job may read: fixed when it starts, checked at every step.

    version = version_of(db, forecast_store)
    changed(version, version_of(db, forecast_store))     # [] or what is different, in plain words

The version is three hashes of what is really read: the warehouse file, the forecast store, and
the files that say what a number means. So a new release with the same data does not stop a job,
and a new definition of a metric does.
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Any

from agentic_reporting.investigate.dims import DEFAULT_CUTS
from agentic_reporting.schema_graph import DEFAULT_METRICS, ROOT

DEFINITIONS = (Path(DEFAULT_METRICS), ROOT / "specs" / "entities.yaml", Path(DEFAULT_CUTS))
WORDS = {"warehouse": "the sales data", "forecasts": "the forecasts", "definitions": "the metric definitions"}
NONE = "none"


@lru_cache(maxsize=32)
def _hash(path: str, modified_ns: int, size: int) -> str:
    """``modified_ns`` and ``size`` are only the cache's key: a changed file is hashed again."""
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()[:16]


def _mark(path: str | Path | None) -> str:
    if path is None or not Path(path).is_file():
        return NONE
    stat = Path(path).stat()
    return _hash(str(path), stat.st_mtime_ns, stat.st_size)


def version_of(db: str | Path, forecasts: Any) -> dict[str, str]:
    """``forecasts``: a ``forecast_chat.Forecasts``, a store path, or None."""
    store = getattr(forecasts, "store", forecasts)
    definitions = hashlib.sha256("".join(_mark(path) for path in DEFINITIONS).encode()).hexdigest()[:16]
    return {"warehouse": _mark(db), "forecasts": _mark(store), "definitions": definitions}


def changed(fixed: dict[str, str], now: dict[str, str]) -> list[str]:
    """What is not the same any more, in words a person knows."""
    return [words for part, words in WORDS.items() if fixed.get(part) != now.get(part)]
