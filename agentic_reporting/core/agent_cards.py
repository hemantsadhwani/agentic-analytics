"""The Agents page: one card per agent, from ``agent.yaml``, the release record and Operations.

The numbers are the last 24 hours of the Operations rows (``ops.py``), the same as on that page. Only the
agents that answer questions write such rows. Every other agent's card has no numbers, and the page then
says "not measured".
"""

from __future__ import annotations

import json

from agentic_reporting.core import ops, prompts
from agentic_reporting.core.agent_manifest import all_manifests
from agentic_reporting.core.kept import Kept
from agentic_reporting.core.quality_views import AgentCard, AgentCards, AgentNumbers
from agentic_reporting.core.release_record import RECORD, current_release
from agentic_reporting.core.store import store_from_env


def cards() -> AgentCards:
    """A card for every agent of the running release."""
    return _CARDS()


def _build() -> AgentCards:
    record = json.loads((prompts.ROOT / RECORD).read_text(encoding="utf-8"))["agents"]
    found = ops.numbers_by_agent(store_from_env())
    numbers = {agent: AgentNumbers.model_validate(row) for agent, row in found.items()}
    return AgentCards(release=current_release(), agents=[
        AgentCard(manifest=manifest, prompt_hashes=record[manifest.name]["prompts"],
                  numbers=numbers.get(manifest.name)) for manifest in all_manifests()])


_CARDS = Kept(_build, ops.CACHE_SECONDS)
