"""The Agents page: one card per agent, from ``agent.yaml``, the release record and Operations.

The numbers are the last 24 hours of the Operations rows (``ops.py``), the same as on that page. The chat,
and the agents that work on a case, write such rows. Every other agent's card has no numbers, and the page
then says "not measured".
"""

from __future__ import annotations

import json

from agentic_reporting.core import ops, prompts
from agentic_reporting.core.agent_manifest import all_manifests
from agentic_reporting.core.kept import Kept
from agentic_reporting.core.quality_views import AgentCard, AgentCards, AgentNumbers
from agentic_reporting.core.release_record import RECORD, current_release
from agentic_reporting.core.store import store_from_env

# These calls do not go through ``providers.get_provider``, where a call gets its span and its stamp, and the
# functions that make them have no tracing (infra/modules/app/ingest.tf).
CALLS_WITHOUT_STAMP = [
    "Reading pictures and scanned pages when a document comes in.",
    "Screening a new document for orders to a model.",
    "Turning text into numbers for the search by meaning."]


def cards() -> AgentCards:
    """A card for every agent of the running release."""
    return _CARDS()


def _build() -> AgentCards:
    record = json.loads((prompts.ROOT / RECORD).read_text(encoding="utf-8"))["agents"]
    found = ops.numbers_by_agent(store_from_env())
    numbers = {agent: AgentNumbers.model_validate(row) for agent, row in found.items()}
    return AgentCards(release=current_release(), agents=[
        AgentCard(manifest=manifest, prompt_hashes=record[manifest.name]["prompts"],
                  skill_hashes=record[manifest.name]["skills"],
                  numbers=numbers.get(manifest.name)) for manifest in all_manifests()],
        calls_without_stamp=CALLS_WITHOUT_STAMP)


_CARDS = Kept(_build, ops.CACHE_SECONDS)
