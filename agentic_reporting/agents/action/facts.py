"""What a ticket may say: the typed facts of its case, and the plain text that code makes from them.

    facts = facts_of_case(case)                 # what the watcher, the investigation and the review left
    brief(case, choice, facts)                  # what the model reads: names and figures, no free text
    template(case, choice)                      # the ticket in code's own words, when a draft is refused
"""

from __future__ import annotations

import calendar
import textwrap
from typing import Any

from agentic_reporting.workflows.tower.records import (
    DRAFT_TITLE_CHARS,
    Case,
    TicketChoice,
    TicketKind,
    Verdict,
)
from agentic_reporting.workflows.tower.sighting import Fact

# What the reader of each ticket is asked to do.
ASK: dict[TicketKind, str] = {
    "data_gap": "Please load the missing days.",
    "model_review": "Please raise this series at the next model review.",
    "sales_change": "Please check what changed there."}
# What the demand agent's verdict means, in words.
VERDICT: dict[Verdict, str] = {
    "keep": "the forecast can stay as it is", "watch": "watch this forecast for another month",
    "re_evaluate": "raise this forecast at the next model review"}


def month_words(month: str) -> str:
    """``2013-06`` as a person writes it: "June 2013"."""
    return f"{calendar.month_name[int(month[5:])]} {month[:4]}"


def facts_of_case(case: Case) -> list[Fact]:
    """Every figure the ticket may quote, each once."""
    facts = [*case.facts]
    if case.finding:
        facts += case.finding.facts
        if part := case.finding.clear_part:
            facts.append(Fact(name="clear_part_share_pct", value=part.share_pct, unit="percent"))
    if case.review:
        facts += case.review.facts
    return list(dict.fromkeys(facts))


def brief(case: Case, choice: TicketChoice, facts: list[Fact]) -> dict[str, Any]:
    """What the model gets to write from. Code wrote every word of it."""
    clear_part = case.finding.clear_part if case.finding else None
    return {"what_happened": case.title,
            "month": month_words(case.month),
            "reader": choice.owner,
            "ask": ASK[choice.kind],
            "part_with_most_of_the_change": clear_part.model_dump() if clear_part else None,
            "forecast_team_says": VERDICT[case.review.verdict] if case.review else None,
            "facts": [fact.model_dump() for fact in facts]}


def template(case: Case, choice: TicketChoice) -> tuple[str, str]:
    """The title and the text of a ticket, written by code alone."""
    title = textwrap.shorten(case.title, DRAFT_TITLE_CHARS, placeholder=" ...")
    return title, f"{_numbers(case) or case.title + '.'} {ASK[choice.kind]}"


def _numbers(case: Case) -> str:
    """The forecast and the sales in one sentence; empty for a case without them."""
    units = {fact.name: fact.value for fact in case.facts if fact.unit == "units"}
    if not {"forecast_units", "actual_units"} <= set(units):
        return ""
    return (f"The forecast for {month_words(case.month)} was {units['forecast_units']:,.0f} units, "
            f"and {units['actual_units']:,.0f} were sold.")
