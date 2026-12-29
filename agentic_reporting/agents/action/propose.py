"""Drafting the ticket: code picks which one (``records.choose_ticket``), a model writes its words."""

from __future__ import annotations

from agentic_reporting.core.providers.base import Provider
from agentic_reporting.workflows.tower.records import Case


def propose(case: Case, writer: Provider) -> Case:
    """The case with its proposed ticket; closed as ``no_action`` when no ticket fits."""
    raise NotImplementedError("built by stream BE2")
