"""The Agents page: one card per agent, from ``agent.yaml``, the release record and Operations."""

from __future__ import annotations

from agentic_reporting.core.quality_views import AgentCards


def cards() -> AgentCards:
    """A card for every agent of the running release."""
    raise NotImplementedError("built by stream BE3")
