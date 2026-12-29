"""What one question carries: its options, the database it runs against, and its words as read."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentic_reporting.data.documents import Documents
from agentic_reporting.data.schema_graph import (
    DEFAULT_METRICS,
    LinkResult,
)
from agentic_reporting.data.values import ValueIndex


@dataclass(frozen=True)
class AskOptions:
    """Everything one question may carry besides the question, the database and the two models.

    ``metric``: the user's answer to a clarifying question (the governed metric to use).
    ``audit``: the audit log (None: no audit line). ``audit_extra``: fields added to the audit
    line (``session`` adds user, thread, turn and the raw message); the pipeline never reads them.
    ``forecasts``: a ``forecast_chat.Forecasts`` (store, picker), or None: forecast
    questions then get a plain "not set up here" answer, never a SQL answer.
    ``graph``: a ``graph_chat.Graph`` (the knowledge graph and its Cypher writer), or None:
    graph questions then go to the documents, as before.
    ``reader``: a ``reader.Reader`` (the tuned question reader, ADR-0032), or None (off): it
    is asked only where word matching gives up or two metric phrases tie.
    ``investigator``: an ``investigation.investigator.Investigator`` (ADR-0035), or None (off,
    today's behaviour exactly): a "why did it change" question with a governed metric is
    investigated instead of answered "not understood". Only the streaming routes set one.
    ``readers``: the groups of the person who asks; None: only documents open to everybody."""
    metric: str | None = None
    metrics_path: str | Path = DEFAULT_METRICS
    audit: Path | None = None
    audit_extra: dict[str, Any] | None = None
    documents: Documents | None = None
    forecasts: Any = None
    graph: Any = None
    reader: Any = None
    investigator: Any = None
    readers: frozenset[str] | None = None


@dataclass(frozen=True)
class Warehouse:
    """The database a question runs against, with its schema graph and its value index."""
    db: str | Path
    schema: Any                       # schema_graph.build_schema_graph's networkx graph
    index: ValueIndex


@dataclass(frozen=True)
class Asked:
    """One question as word matching read it: the schema link, the value matches, and the
    question's words with the values taken out (where the time rules look)."""
    question: str
    link: LinkResult
    matches: list[Any]
    rest: str
