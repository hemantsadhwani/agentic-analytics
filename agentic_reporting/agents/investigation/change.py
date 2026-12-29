"""The typed way in: explain one month of one forecast series or one sales source. No question is read.

    told = explain(investigator, Change("2013-06", "under", series="Bikes|Canada"))
    told.sentences          # checked, as in the chat
    told.clear_part         # StandOut: the part that holds most of the change, or None

The chat's way in reads a question and guesses its scope and its two periods (``gate.py``). Code that
found a change knows them, so it gives them here. After that it is the same team and the same graph.

The month is compared with the month before. Sales can still have risen while they stayed under their
forecast (all products in July 2013). Then the part with most of the RISE says nothing about the
shortfall, so there is no clear part.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Literal

from agentic_reporting.agents.investigation import code_first, dims, graph, record
from agentic_reporting.agents.investigation.code_first import StandOut
from agentic_reporting.agents.investigation.forecast_evidence import (
    CATEGORY,
    REGION,
    UNIT_METRIC,
    month_period,
)
from agentic_reporting.agents.investigation.gate import Gate
from agentic_reporting.agents.investigation.investigator import Investigator, prepare
from agentic_reporting.agents.investigation.lines import nice
from agentic_reporting.agents.investigation.plan import PeriodPair, Scope, ScopeFilter
from agentic_reporting.core import tracing
from agentic_reporting.core.check import SENTENCE_END_RE

ALL_SERIES = "total"
SOURCE = "FactSales.Channel"


class NothingToCompare(ValueError):
    """The two months have no totals to compare, so there is nothing to explain."""


@dataclass(frozen=True)
class Change:
    """What to explain: the units of ``series`` in ``month`` were under or over their forecast, or the
    data of ``source`` stops inside the month."""
    month: str
    direction: Literal["under", "over", "stops"]
    series: str = ALL_SERIES
    source: str = ""


@dataclass(frozen=True)
class Explained:
    """What the team found. ``before`` and ``now`` are the units of the two months."""
    sentences: list[str]
    before: float
    now: float
    clear_part: StandOut | None
    answer_mode: str                    # "model", or "code" when no summary passed its checks
    spent: dict[str, Any] = field(default_factory=dict)      # the meter: model calls, dollars, tokens


def explain(investigator: Investigator, change: Change) -> Explained:
    """Run the investigation team on ``change``. ``NothingToCompare`` when a month has no sales."""
    scope = dims.scope(investigator.db, UNIT_METRIC, _filters(change))
    periods = _periods(change.month)
    gate = Gate("investigate", scope=scope, periods=periods, understood=[periods.understood])
    run, _, why = prepare(investigator, gate, _label(change, scope))
    if run is None:
        raise NothingToCompare(why)
    tracing.annotate(investigation=run.id)
    record.log(run.id, "started", metric=scope.metric, periods=[periods.a.label, periods.b.label],
               owner=investigator.owner, trace_id=tracing.trace_id())
    state = graph.execute(run, investigator.store)
    written, spent = state["written"], run.meter.to_dict()
    record.log(run.id, "finished", answer_mode=written.answer_mode, model_calls=spent["model_calls"],
               cost_usd=spent["cost_usd"], ms=spent["ms"])
    clear = code_first.clearest(run, graph.found_in(run, state["results"]))
    return Explained(_sentences(written.text), run.total.total_a, run.total.total_b,
                     clear if _same_way(change, run.total.change) else None, written.answer_mode, spent)


def _filters(change: Change) -> list[ScopeFilter]:
    category, _, region = change.series.partition("|")
    named = [("product category", CATEGORY, "" if change.series == ALL_SERIES else category),
             ("sales territory region", REGION, region), ("channel", SOURCE, change.source)]
    return [ScopeFilter(column=column, label=label, values=[value])
            for label, column, value in named if value]


def _periods(month: str) -> PeriodPair:
    now = month_period(month)
    before = month_period((date.fromisoformat(now.start) - timedelta(days=1)).isoformat()[:7])
    return PeriodPair(a=before, b=now, relation="previous_period",
                      understood=f"{nice(now)} is compared with the month before, {nice(before)}.")


def _label(change: Change, scope: Scope) -> str:
    """The change in words. The models read it as the subject; no code reads it back."""
    parts = ", ".join(value for part in scope.filters for value in part.values) or "all products"
    how = "stop early" if change.direction == "stops" else f"were {change.direction} their forecast"
    return f"Units sold ({parts}) in {nice(month_period(change.month))} {how}. Where does the change sit?"


def _same_way(change: Change, moved: float | None) -> bool:
    """Whether sales moved to the side of the forecast that they ended on."""
    if change.direction == "stops" or not moved:
        return False
    return (moved < 0) == (change.direction == "under")


def _sentences(text: str) -> list[str]:
    """``text`` as a list of sentences, each with its full stop."""
    starts = [0, *(end.end() for end in SENTENCE_END_RE.finditer(text)), len(text)]
    pieces = [text[start:end].strip() for start, end in zip(starts, starts[1:], strict=False)]
    return [piece for piece in pieces if piece]
