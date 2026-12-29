"""What a turn needs, what it gives back, and where a message arrives."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from agentic_reporting.agents.sales_chat import chat
from agentic_reporting.core.chat_limits import Limits
from agentic_reporting.core.ratelimit import RateLimiter
from agentic_reporting.core.store import StateStore


@dataclass
class Deps:
    """Everything a turn needs, built once per process."""
    db: str | Path
    sql_provider: Any
    answer_provider: Any
    store: StateStore
    limiter: RateLimiter
    documents: Any = None
    forecasts: Any = None
    graph: Any = None             # graph_chat.Graph: the knowledge graph route (ADR-0030)
    reader: Any = None            # reader.Reader: the tuned question reader (ADR-0032), or off
    investigator: Any = None      # investigate.Investigator (ADR-0035): set per turn, or off
    embedder: Any = None          # for "you asked before"; None switches it off
    cases: Any = None             # long_investigation.cases.Cases (ADR-0049), or off
    audit: Path | None = None
    limits: Limits = field(default_factory=Limits.from_env)
    budget: Any = None            # day_budget: the one dollar cap everybody shares, or none (a laptop)
    clock: Callable[[], float] = time.time


@dataclass
class Turn:
    """The answer, plus where it sits in the conversation and how the question was read."""
    answer: chat.ChatAnswer
    thread: str | None
    turn: int
    standalone: str
    rewrites: list[str] = field(default_factory=list)
    memory_used: list[str] = field(default_factory=list)
    metric_choice: str | None = None

    @property
    def status(self) -> str:
        """The answer's own status."""
        return self.answer.status

    def to_dict(self) -> dict[str, Any]:
        """The turn as plain data, for JSON and the page."""
        d = asdict(self)
        d["answer"] = self.answer.to_dict()
        return d


@dataclass(frozen=True)
class TurnContext:
    """Where a message arrives: its thread, the thread's previous turn (None for the first) and
    the time, as an ISO string."""

    thread: str
    last: dict[str, Any] | None
    at: str
