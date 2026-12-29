"""What a step of a case works with, built once per worker (``wiring.bench_from_env``)."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentic_reporting.agents.investigation.investigator import Investigator
from agentic_reporting.agents.investigation.long.ledger import Ledger
from agentic_reporting.core.budget import Budget
from agentic_reporting.core.demand_review import Reviews
from agentic_reporting.core.providers.base import LLMResponse, Provider
from agentic_reporting.core.store.base import StateStore
from agentic_reporting.workflows.tower.runs import Runs


@dataclass
class Bench:
    """The stores, the agents and the switches of one worker. ``tickets`` and ``tickets_today`` belong to
    the action agent: where a ticket is opened, and what was opened today."""
    state: StateStore
    ledger: Ledger
    investigator: Investigator
    forecasts: Path | None                  # the forecast store; None: it was never written
    writer: Provider                        # the model that writes the ticket's words
    tickets: Any
    tickets_today: Callable[[], Any]
    runs: Runs
    reviews: Reviews | None = None          # None: the demand agent is switched off
    paused: bool = False                    # the owner's kill switch (DEMO_ENABLED)
    sleep: Callable[[float], None] = field(default=time.sleep)


class Counted:
    """A provider that adds up what its replies cost, for the ledger."""

    def __init__(self, inner: Provider) -> None:
        self.inner, self.name, self.model = inner, inner.name, inner.model
        self.spent = Budget()

    def complete(self, **call: Any) -> LLMResponse:
        """The inner provider's reply, counted."""
        reply = self.inner.complete(**call)
        self.spent.charge(reply.cost_usd)
        return reply
