"""Put the tower's parts together from the environment: the bench of the step function."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from agentic_reporting.agents.action.ticket_items import TicketItems
from agentic_reporting.agents.action.tickets_client import tickets_from_env
from agentic_reporting.agents.investigation.investigator import investigator_for, readable_by
from agentic_reporting.agents.investigation.long.ledger import Ledger
from agentic_reporting.core import demand_review
from agentic_reporting.core.blobs import open_blobs
from agentic_reporting.core.day_budget import budget_from_env
from agentic_reporting.core.providers.router import get_provider
from agentic_reporting.core.store import open_from_env
from agentic_reporting.workflows.tower.bench import Bench
from agentic_reporting.workflows.tower.caps import book_of
from agentic_reporting.workflows.tower.records import DAYS_TO_DECIDE
from agentic_reporting.workflows.tower.runs import runs_from_env

EVERYBODY: frozenset[str] = frozenset()         # no group: only documents that are open to everybody


def bench_from_env(app: Any) -> Bench:
    """The bench over the chat app's database, models and documents. A visitor may start a case and read
    it, so the specialists see only the documents that are open to everybody."""
    state = open_from_env()
    ledger = Ledger(state, open_blobs(os.environ["BLOB_STORE"]), budget_from_env(),
                    keep_days=DAYS_TO_DECIDE, book_of=lambda case: book_of(case.owner))
    return Bench(state=state, ledger=ledger, investigator=readable_by(investigator_for(app), EVERYBODY),
                 forecasts=forecast_file(app), writer=get_provider(), tickets=tickets_from_env(state),
                 tickets_today=TicketItems(state).today, runs=runs_from_env(),
                 reviews=demand_review.from_env(), paused=not app.enabled)


def forecast_file(app: Any) -> Path | None:
    """The forecast store of the chat app; None while none was written."""
    forecasts = app.current_forecasts()
    return Path(forecasts.store) if forecasts else None
