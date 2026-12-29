"""The plan, the tasks and what a task returns. Shapes only.

Two kinds of shape live here:

* **What a model returns** (typed output, forced tool use): ``Plan``, ``FollowUp``, and the
  analyst's picks, made per question by ``cut_picks_model`` / ``drill_picks_model`` so that a
  cut or a member is an enum of the names code allows. A model never writes a metric, a filter,
  a date or a number into any of them: code copies the scope into every task.
* **What code runs and keeps**: ``Task`` (one agent, one ask, its live status) and ``Result``
  (the findings of one task, with the rows they were computed from, for the checker).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, create_model

from agentic_reporting.agents.investigation.plan import Cut, ForecastEvidence, Within
from agentic_reporting.agents.investigation.wire import AGENT_LABEL, WireFinding, WireTask

AgentName = Literal["sales", "forecast", "documents", "relationships"]
FollowAgent = Literal["sales", "documents", "relationships"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- model outputs ---------------------------------------------------------------------------

class PlannedTask(_Model):
    agent: AgentName = Field(description="the agent that runs this task")
    ask: str = Field(description="one short plain question for that agent, no numbers")


class Plan(_Model):
    """The planner's round 1: up to 6 tasks in the schema; the validator allows one fewer when
    code adds round 1's minimum (one of the round's ``tasks_per_round``)."""
    reasoning: str = Field(description="one sentence: why these tasks (no numbers)")
    tasks: list[PlannedTask] = Field(min_length=1, max_length=6)


def follow_up_model(movers: list[str]) -> type[BaseModel]:
    """``FollowUp`` with ``mover`` as an enum of the movers code listed."""
    task = create_model("FollowUpTask", __config__=ConfigDict(extra="forbid"),
                        agent=(FollowAgent, Field(description="the agent that runs this task")),
                        mover=(Literal[tuple(movers)], Field(  # type: ignore[valid-type]
                            description="one name from MOVERS, copied exactly")),
                        ask=(str, Field(description="one short plain question, no numbers")))
    return create_model("FollowUp", __config__=ConfigDict(extra="forbid"),
                        reasoning=(str, Field(description="one sentence (no numbers)")),
                        tasks=(list[task], Field(max_length=3)))  # type: ignore[valid-type]


class NoFollowUp(_Model):
    """The follow-up when no mover exists (nothing to drill into)."""
    reasoning: str
    tasks: list[dict[str, Any]] = Field(default_factory=list, max_length=0)


def cut_picks_model(allowed: list[str], most: int) -> type[BaseModel]:
    """The analyst's cut picks: 1 to ``most`` names from ``allowed``."""
    return create_model("CutPicks", __config__=ConfigDict(extra="forbid"),
                        reasoning=(str, Field(description="one sentence (no numbers)")),
                        cuts=(list[Literal[tuple(allowed)]],  # type: ignore[valid-type]
                              Field(min_length=1, max_length=most,
                                    description="cut names from CUTS, most useful first")))


def drill_picks_model(inside: list[str], cuts: list[str], most: int) -> type[BaseModel]:
    """The analyst's drill-downs: 0 to ``most`` pairs (a member from INSIDE, a cut from CUTS)."""
    pick = create_model("DrillPick", __config__=ConfigDict(extra="forbid"),
                        inside=(Literal[tuple(inside)], Field(  # type: ignore[valid-type]
                            description="one entry of INSIDE, copied exactly")),
                        cut=(Literal[tuple(cuts)], Field(  # type: ignore[valid-type]
                            description="one cut name from CUTS")))
    return create_model("DrillPicks", __config__=ConfigDict(extra="forbid"),
                        reasoning=(str, Field(description="one sentence (no numbers)")),
                        drills=(list[pick], Field(max_length=most)))  # type: ignore[valid-type]


# --- what code runs ----------------------------------------------------------------------------

@dataclass
class Task:
    """One task: one agent, one ask. ``within``/``mover``/``terms`` are set by code from the
    scope and the round-1 findings, never by a model."""
    id: str
    agent: str
    ask: str
    round: int = 1
    within: Within | None = None           # sales, round 2: run inside this member
    mover: str | None = None               # documents / relationships, round 2: about this name
    mover_cut: str | None = None           # the cut the mover is a member of
    terms: list[str] = field(default_factory=list)       # documents: extra search words
    cuts: list[str] = field(default_factory=list)        # sales: preset cuts (no model pick)
    require: list[str] = field(default_factory=list)     # sales: cuts run besides the picks
    problems: list[str] = field(default_factory=list)    # a retry: what failed last time
    status: str = "queued"
    steps: list[str] = field(default_factory=list)
    ms: int | None = None
    note: str = ""
    added_by: str = ""                     # who added the task when no model asked for it

    @property
    def label(self) -> str:
        return AGENT_LABEL[self.agent]

    def wire(self) -> WireTask:
        note = "; ".join(x for x in (self.added_by, self.note) if x)
        return WireTask(id=self.id, agent=self.agent, label=self.label,  # type: ignore[arg-type]
                        ask=self.ask, round=self.round, status=self.status,  # type: ignore[arg-type]
                        steps=list(self.steps), ms=self.ms, note=note)


@dataclass
class Found:
    """One finding and what it was computed from (the checker reads ``cut``/``evidence``/``rows``)."""
    wire: WireFinding
    cut: Cut | None = None
    evidence: ForecastEvidence | None = None
    rows: list[dict[str, Any]] = field(default_factory=list)   # promotions, graph rows
    retryable: bool = False                 # a model picked it: one retry may fix it


@dataclass
class Result:
    """What one task returns. ``record``: tools, SQL, row counts, for the run record."""
    task_id: str
    status: str                             # done | failed
    found: list[Found] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    ms: int = 0
    note: str = ""
    record: dict[str, Any] = field(default_factory=dict)
    unfinished: bool = False                # a cap or the deadline stopped it
