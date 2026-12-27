"""Put the parts together from the environment: the bench of a step, and the desk of the API.

Both use the same store, books and past cases, so what a step writes is what the page reads.
"""

from __future__ import annotations

import os
from typing import Any

from agentic_reporting.blobs import open_blobs
from agentic_reporting.day_budget import budget_from_env
from agentic_reporting.embeddings import get_embedder
from agentic_reporting.long_investigation import rules as settings
from agentic_reporting.long_investigation.access import CognitoDirectory
from agentic_reporting.long_investigation.bench import Bench
from agentic_reporting.long_investigation.cases import Cases, open_cases
from agentic_reporting.long_investigation.desk import Desk
from agentic_reporting.long_investigation.ledger import Ledger
from agentic_reporting.long_investigation.records import Records
from agentic_reporting.long_investigation.rules import LongRules
from agentic_reporting.long_investigation.states import StepFunctions
from agentic_reporting.store.base import StateStore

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
    from agentic_reporting.investigate.investigator import investigator_for
    from agentic_reporting.store.dynamodb import DynamoStore
    rules, store = settings.load(), DynamoStore(os.environ["STATE_TABLE"])
    return Bench(Records(store, rules),
                 _ledger(store, open_blobs(os.environ["BLOB_STORE"]), budget_from_env(), rules),
                 investigator_for(app), CognitoDirectory(settings.user_pool()),
                 StepFunctions(settings.state_machine()), rules, cases=cases_from_env(store, rules),
                 paused=not app.enabled)
