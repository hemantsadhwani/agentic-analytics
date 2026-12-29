"""What a ticket may say: the typed facts of its case, and the sentences that code writes from them.

    facts = facts_of_case(case)                 # what the watcher, the investigation and the review left
    brief(case)                                 # what the model reads: the sales against the forecast
    body_of(case, choice, opening)              # the whole text: the opening, the part, what is asked
    template(case)                              # a title and an opening by code, when a draft is refused

A model writes the title and the opening only. Code writes the sentence about the part and the one that
asks: on dev a small model put the wrong units and a false claim next to a part (29 Dec 2026).
"""

from __future__ import annotations

import textwrap
from typing import Any

from agentic_reporting.agents.investigation.cuts import has_name
from agentic_reporting.workflows.tower.records import (
    DRAFT_TITLE_CHARS,
    MAX_SENTENCES,
    Case,
    TicketChoice,
    TicketKind,
)
from agentic_reporting.workflows.tower.sighting import Fact, month_words

# What the reader of each ticket is asked to do.
ASK: dict[TicketKind, str] = {
    "data_gap": "Please load the missing days.",
    "model_review": "Please raise this series at the next model review.",
    "sales_change": "Please check what changed there."}
WHOLE = 100.0               # percent: a part with more than this moved further than the whole did


def facts_of_case(case: Case) -> list[Fact]:
    """Every figure the ticket may quote, each once."""
    facts = [*case.facts]
    if case.finding:
        facts += case.finding.facts
        part = case.finding.clear_part
        if part and part.share_pct <= WHOLE:
            facts.append(Fact(name="clear_part_share_pct", value=part.share_pct, unit="percent"))
    if case.review:
        facts += case.review.facts
    return list(dict.fromkeys(facts))


def brief(case: Case) -> dict[str, Any]:
    """What the model gets to write from: what happened, and the figures of it. Code wrote every word."""
    return {"what_happened": case.title, "month": month_words(case.month),
            "facts": [fact.model_dump() for fact in case.facts]}


def part_sentence(case: Case) -> str:
    """The part with most of the change, in one sentence; empty without such a part, or when it has no name.

    "112% of the change" puzzles a reader: it happens when the other parts moved the other way. So a share
    over 100% is said in words."""
    part = case.finding.clear_part if case.finding else None
    if part is None or not has_name(part.part):
        return ""
    units = next((fact.value for fact in case.finding.facts if fact.name == "clear_part_change_units"), None)
    if not units:
        return ""
    split = part.split.removeprefix("product ").removeprefix("sales territory ")
    moved = "rose" if units > 0 else "fell"
    size = "more than the whole change" if part.share_pct > WHOLE else f"{part.share_pct:g}% of the change"
    return f"The {part.part} {split} {moved} by {abs(units):,.0f} units from the month before, {size}."


def code_sentences(case: Case, choice: TicketChoice) -> list[str]:
    """The sentences that code adds after the opening: the part, when there is one to name, and the ask."""
    return [sentence for sentence in (part_sentence(case), ASK[choice.kind]) if sentence]


def most_opening_sentences(case: Case, choice: TicketChoice) -> int:
    """How many sentences are left for the opening."""
    return MAX_SENTENCES - len(code_sentences(case, choice))


def opening_length(case: Case, choice: TicketChoice) -> str:
    """How long the opening may be, as the prompt says it. "At most 1" got two sentences from the model."""
    most = most_opening_sentences(case, choice)
    return "exactly one short sentence" if most == 1 else f"at most {most} short sentences"


def body_of(case: Case, choice: TicketChoice, opening: str) -> str:
    """The whole text of the ticket."""
    opening = opening.strip()
    if not opening.endswith((".", "!", "?")):
        opening += "."
    return " ".join([opening, *code_sentences(case, choice)])


def template(case: Case) -> tuple[str, str]:
    """The title and the opening, written by code alone."""
    title = textwrap.shorten(case.title, DRAFT_TITLE_CHARS, placeholder=" ...")
    return title, _numbers(case) or f"{case.title}."


def _numbers(case: Case) -> str:
    """The forecast and the sales in one sentence; empty for a case without them."""
    units = {fact.name: fact.value for fact in case.facts if fact.unit == "units"}
    if not {"forecast_units", "actual_units"} <= set(units):
        return ""
    return (f"The forecast for {month_words(case.month)} was {units['forecast_units']:,.0f} units, "
            f"and {units['actual_units']:,.0f} were sold.")
