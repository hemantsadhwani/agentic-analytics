"""The step ``investigate``: the investigation team explains the change, and its answer becomes a finding.

The case knows its series, its month and its side, so the team is asked through its typed way in
(``agents/investigation/change.py``). No question is written and read again.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agentic_reporting.agents.investigation.change import (
    ALL_SERIES,
    Change,
    Explained,
    NothingToCompare,
    explain,
)
from agentic_reporting.agents.investigation.investigator import Investigator
from agentic_reporting.agents.investigation.long.ledger import Done
from agentic_reporting.core import progress
from agentic_reporting.workflows.tower.records import Case, ClearPart, Finding
from agentic_reporting.workflows.tower.sighting import SEP, Fact, plain_line

REGION_SPLIT = "sales_territory_region"


def find(investigator: Investigator, case: Case, listen: Callable[[str, dict[str, Any]], None]) -> Done:
    """The finding of ``case`` and what it cost. ``listen`` hears each specialist start and end."""
    try:
        with progress.updates(listen):
            told = explain(investigator, change_of(case))
    except NothingToCompare as nothing:
        finding = Finding(sentences=[f"{case.title}.", str(nothing)], region=_series_region(case))
        return Done({"finding": finding.model_dump(mode="json")})
    return Done({"finding": finding_of(case, told).model_dump(mode="json")},
                told.spent["cost_usd"], told.spent["model_calls"])


def change_of(case: Case) -> Change:
    """What the team must explain."""
    if case.kind == "data_gap":
        return Change(case.month, "stops", source=case.series)
    under = any(fact.name == "under_forecast_pct" for fact in case.facts)
    return Change(case.month, "under" if under else "over", series=case.series)


def finding_of(case: Case, told: Explained) -> Finding:
    """The team's answer as a finding: its sentences, and the figures a ticket may quote. The figures of
    the month itself are facts of the case already."""
    facts = [Fact(name="month_before_units", value=told.before, unit="units"),
             Fact(name="change_units", value=round(told.now - told.before, 2), unit="units")]
    if told.before:
        percent = round(100 * (told.now - told.before) / told.before, 1)
        facts.append(Fact(name="change_pct", value=percent, unit="percent"))
    region, part = _series_region(case), told.clear_part
    if part is None:
        return Finding(sentences=_sentences(case, told), facts=facts, region=region)
    before, now = (value or 0.0 for value in part.values)
    facts += [Fact(name="clear_part_month_before_units", value=before, unit="units"),
              Fact(name="clear_part_units", value=now, unit="units"),
              Fact(name="clear_part_change_units", value=round(now - before, 2), unit="units")]
    clear = ClearPart(split=part.split, part=part.part, share_pct=round(100 * part.share, 1))
    if not region and part.cut == REGION_SPLIT:
        region = part.part
    return Finding(sentences=_sentences(case, told), facts=facts, clear_part=clear, region=region)


def _sentences(case: Case, told: Explained) -> list[str]:
    """The team's sentences in plain words. A gap comes first in its own case: the team only mentions it."""
    said = [plain_line(case.series, case.month, sentence) for sentence in told.sentences]
    return [f"{case.title}.", *said] if case.kind == "data_gap" else said


def _series_region(case: Case) -> str:
    """The region in the name of the series ("Bikes|Canada"), or nothing."""
    if case.kind == "data_gap" or case.series == ALL_SERIES:
        return ""
    return case.series.partition(SEP)[2]
