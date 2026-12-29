"""The rules a proposed ticket must pass before a person is asked. Code only.

    results = check_rules(case, today)          # one result for each rule, in the order below
    text_problems(title, body)                  # the two rules about words, also for a person's edit

What is allowed is in ``specs/tickets.yaml``: the owners of each kind of ticket, and the daily caps.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache

import yaml
from pydantic import BaseModel, ConfigDict, Field

from agentic_reporting.agents.action.tickets_contract import REPLAY_MARK
from agentic_reporting.core.prompt_guard import find_order
from agentic_reporting.core.prompts import ROOT
from agentic_reporting.data.ingest.checks import find_pii
from agentic_reporting.workflows.tower.records import (
    Case,
    ProposedAction,
    RuleName,
    RuleResult,
    TicketKind,
    TicketOwner,
    choose_ticket,
)

SPEC = ROOT / "specs" / "tickets.yaml"
# A person's name after a title or a greeting. A bare name is not found: code cannot tell it from a product.
PERSON = re.compile(r"\b(?:Mr|Mrs|Ms|Miss|Dr|Prof|Dear|Hi|Hello)\b\.?\s+[A-Z][a-z]+")


@dataclass(frozen=True)
class Today:
    """What was opened today already; the daily caps count from it."""

    tickets: int
    jira_tickets: int


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DailyCaps(_Strict):
    """The most tickets in one day: in both stores together, and in Jira alone."""
    all: int = Field(ge=0)
    jira: int = Field(ge=0)


class TicketSpec(_Strict):
    """``specs/tickets.yaml``: who may get which ticket, and how many a day."""
    owners: dict[TicketKind, list[TicketOwner]]
    a_day: DailyCaps


@cache
def spec() -> TicketSpec:
    """The checked spec file, read once per process."""
    return TicketSpec.model_validate(yaml.safe_load(SPEC.read_text(encoding="utf-8")))


def check_rules(case: Case, today: Today) -> list[RuleResult]:
    """One result per rule (``records.RuleName``), each with its reason when it is broken."""
    if case.action is None:
        raise ValueError("there is no proposed ticket to check")
    text = text_problems(case.action.title, case.action.body)
    reasons: dict[RuleName, str] = {
        "allowed_kind": _kind_problem(case, case.action),
        "allowed_owner": _owner_problem(case.action),
        "one_ticket_per_case": "This case has a ticket already." if case.ticket else "",
        "daily_cap": _cap_problem(today),
        "no_personal_data": text.get("no_personal_data", ""),
        "safe_text": text.get("safe_text", "")}
    return [RuleResult(rule=rule, passed=not reason, reason=reason) for rule, reason in reasons.items()]


def text_problems(title: str, body: str) -> dict[RuleName, str]:
    """The broken rules about words, each with its reason. It never repeats a personal value."""
    text, found = f"{title}\n{body}", {}
    personal = sorted({hit.kind for hit in find_pii(text)} | ({"name"} if PERSON.search(text) else set()))
    if personal:
        found["no_personal_data"] = f"The text holds personal data ({', '.join(personal)})."
    if title.lower().startswith(REPLAY_MARK.strip().lower()):
        found["safe_text"] = f'The title may not start with "{REPLAY_MARK.strip()}": code adds that mark.'
    if order := find_order(text):
        found["safe_text"] = f'The text holds an order to a model: "{order}".'
    return found


def _kind_problem(case: Case, action: ProposedAction) -> str:
    """The ticket must be the one that code picks for this case, whatever a draft says."""
    verdict = case.review.verdict if case.review else None
    fits = choose_ticket(case.kind, case.finding, verdict) if case.finding else None
    if fits is None or fits.kind != action.kind:
        return f"A {action.kind} ticket does not fit this case."
    return "" if action.kind in spec().owners else f"A {action.kind} ticket is not allowed."


def _owner_problem(action: ProposedAction) -> str:
    if action.owner in spec().owners.get(action.kind, []):
        return ""
    return f"{action.owner} is not on the list of owners for a {action.kind} ticket."


def _cap_problem(today: Today) -> str:
    caps = spec().a_day
    if today.tickets >= caps.all:
        return f"Today's {caps.all} tickets are used up. They start again at 00:00 UTC."
    if today.jira_tickets >= caps.jira:
        return f"Today's {caps.jira} Jira tickets are used up. They start again at 00:00 UTC."
    return ""
