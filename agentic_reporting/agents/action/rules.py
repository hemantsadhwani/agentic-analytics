"""The rules a proposed ticket must pass before a person is asked. Code only."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_reporting.workflows.tower.records import Case, RuleResult


@dataclass(frozen=True)
class Today:
    """What was opened today already; the daily caps count from it."""

    tickets: int
    jira_tickets: int


def check_rules(case: Case, today: Today) -> list[RuleResult]:
    """One result per rule (``records.RuleName``), each with its reason when it is broken."""
    raise NotImplementedError("built by stream BE2")
