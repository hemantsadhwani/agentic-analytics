"""Put the parts together from the environment: the bench of a step, and the desk of the API.

Both use the same store, books and past cases, so what a step writes is what the page reads.
"""

from __future__ import annotations

import os
from typing import Any

from agentic_reporting.agents.investigation.long import rules as settings
from agentic_reporting.agents.investigation.long.access import CognitoDirectory
from agentic_reporting.agents.investigation.long.bench import Bench
from agentic_reporting.agents.investigation.long.cases import Cases, open_cases
from agentic_reporting.agents.investigation.long.desk import Desk
from agentic_reporting.agents.investigation.long.ledger import Ledger
from agentic_reporting.agents.investigation.long.records import Records
from agentic_reporting.agents.investigation.long.rules import LongRules
from agentic_reporting.agents.investigation.long.states import StepFunctions
from agentic_reporting.core.blobs import open_blobs
from agentic_reporting.core.day_budget import budget_from_env
from agentic_reporting.core.store.base import StateStore
from agentic_reporting.data.embeddings import get_embedder

WAREHOUSE = "adventureworks"       # the source name in the index's name, as for the documents


def _ledger(store: StateStore, blobs: Any, budget: Any, rules: LongRules) -> Ledger:
    return Ledger(store, blobs, budget, keep_days=rules.keep_days)


def cases_from_env(store: StateStore, rules: LongRules) -> Cases:
    return open_cases(WAREHOUSE, get_embedder(os.environ.get("EMBEDDER", "titan")), store, rules)


def desk_from_web(web: Any) -> Desk:
    """The desk over the signed-in API's own store, files and budget (``web_api.Web``)."""
    rules = settings.load()
    return Desk(Records(web.store, rules), _ledger(web.store, web.blobs, web.budget, rules),
                CognitoDirectory(settings.user_pool()), StepFunctions(settings.state_machine()), rules,
                cases=cases_from_env(web.store, rules))


def bench_from_env(app: Any) -> Bench:
    """The bench of the step function, over the chat app's database, models and documents."""
    from agentic_reporting.agents.investigation.investigator import investigator_for
    from agentic_reporting.core.store.dynamodb import DynamoStore
    rules, store = settings.load(), DynamoStore(os.environ["STATE_TABLE"])
    return Bench(Records(store, rules),
                 _ledger(store, open_blobs(os.environ["BLOB_STORE"]), budget_from_env(), rules),
                 investigator_for(app), CognitoDirectory(settings.user_pool()), rules,
                 cases=cases_from_env(store, rules), paused=not app.enabled)
