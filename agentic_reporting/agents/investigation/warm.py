"""Fill every lazy cache on the calling thread, before work fans out to other threads.

    warm(db)                           # schema graph, value index, roll-ups, graph-word pattern
    warm(db, provider=bedrock)         # and the provider's client

The product builds some things on first use and keeps them in module dictionaries
(``chat.knowledge``, ``understood.hierarchy``, ``graph_chat._class_re``) or on an object (a
provider's ``client``). Built from several threads at once they are built several times,
and a slow first build lands on whichever branch runs first. Warming once, on one thread,
makes every branch start equal. Idempotent and cheap after the first call.
"""

from __future__ import annotations

import contextlib
import importlib
import time
from pathlib import Path
from typing import Any

from agentic_reporting.data.schema_graph import DEFAULT_METRICS


def warm(db: str | Path, *, provider: Any = None, metrics_path: str | Path = DEFAULT_METRICS
         ) -> dict[str, int]:
    """Build the caches for ``db`` (and ``provider``'s client). Returns milliseconds per part."""
    from agentic_reporting.agents.sales_chat import graph_chat
    from agentic_reporting.agents.sales_chat.chat import knowledge
    from agentic_reporting.agents.sales_chat.understood import safe_hierarchy
    took: dict[str, int] = {}

    def timed(name: str, fn: Any) -> Any:
        t0 = time.perf_counter()
        out = fn()
        took[name] = int((time.perf_counter() - t0) * 1000)
        return out

    _, idx = timed("knowledge", lambda: knowledge(db, metrics_path))
    timed("hierarchy", lambda: safe_hierarchy(db, idx))
    timed("graph_words", graph_chat._class_re)
    with contextlib.suppress(ImportError):  # the MCP client is an optional extra ([mcp])
        timed("forecast_client", lambda: importlib.import_module("forecasting.client"))
    if provider is not None and hasattr(type(provider), "client"):
        timed("provider_client", lambda: provider.client)
    return took
