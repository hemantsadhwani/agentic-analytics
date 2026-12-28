"""The wire shape of an investigation: what the answer body carries under ``"investigation"``.

This file is the contract between the investigation graph (which fills it) and the stream and
the page (which draw it). It holds display values only: every number in ``lines`` and
``table`` was computed by code from query rows before it got here. No logic lives here.

One ``WireInvestigation`` is sent several times during a run (after the plan, when a task
starts or ends, at the end); each copy is complete in itself, so the page replaces the old
copy with the new one and never merges.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

WIRE_VERSION = 1

Agent = Literal["sales", "forecast", "documents", "relationships"]
AGENT_LABEL: dict[str, str] = {
    "sales": "Sales analyst",
    "forecast": "Forecast check",
    "documents": "Documents",
    "relationships": "Relationships",
}
TaskStatus = Literal["queued", "running", "done", "failed", "skipped"]
FindingStatus = Literal["ok", "nothing", "failed", "unchecked"]
RunStatus = Literal["planning", "running", "writing", "done", "partial"]


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WireTask(_Wire):
    """One task of the plan: one agent, one ask. ``steps`` are the agent's own choices as it
    makes them (the sales analyst's cuts: "by channel", "by category, inside Reseller")."""
    id: str                              # "t1", "t2", ... stable for the whole run
    agent: Agent
    label: str                           # AGENT_LABEL[agent]
    ask: str                             # one plain line: what this agent is asked to find
    round: int = Field(default=1, ge=1)  # the quick investigation has two; a long one has more
    status: TaskStatus = "queued"
    steps: list[str] = Field(default_factory=list)
    ms: int | None = None
    note: str = ""                       # why it failed or was skipped, in plain words


class WireTable(_Wire):
    columns: list[str]
    rows: list[list[Any]]


class WireSource(_Wire):
    id: str
    title: str


class ReviewTarget(_Wire):
    """What the Forecast check offers to the demand-planning agent for review (ADR-0036): the
    series and the months whose actual fell outside the band (at most 3). A pointer for the
    page, not evidence: no line, number or check reads it."""
    series_id: str
    periods: list[str] = Field(min_length=1, max_length=3)


def _absent(v: Any) -> bool:
    return v is None


def _empty(v: Any) -> bool:
    return not v


class WireFinding(_Wire):
    """What one task found. ``lines`` are written by code from the rows. ``checked``: the code
    checker's verdict on this finding against its own rows (None: nothing to check).
    ``review_target``: on a forecast finding outside the band, only when the demand-review
    feature is on in this process; left out of the dump when absent, so a run without it is
    the same JSON, byte for byte, as before the field existed."""
    task_id: str
    agent: Agent
    title: str                           # "Total sales by channel"
    status: FindingStatus = "ok"
    lines: list[str] = Field(default_factory=list)
    table: WireTable | None = None
    sources: list[WireSource] = Field(default_factory=list)
    queries: list[str] = Field(default_factory=list)   # SQL, Cypher or a tool call, as run
    checked: bool | None = None
    note: str = ""
    review_target: ReviewTarget | None = Field(default=None, exclude_if=_absent)


class WireInvestigation(_Wire):
    """The whole run so far. ``data_notes`` is the completeness verdict, always written by
    code. ``unfinished`` names what a cap or the deadline cut off (status ``partial``)."""
    version: Literal[1] = WIRE_VERSION
    id: str
    status: RunStatus
    question: str
    understood: list[str] = Field(default_factory=list)   # metric, filters, the two periods
    plan_source: Literal["planner", "standard"] = "planner"
    # why the planner was or was not asked (code_first); left out of the dump when there is none
    plan_note: str = Field(default="", exclude_if=_empty)
    tasks: list[WireTask] = Field(default_factory=list)
    findings: list[WireFinding] = Field(default_factory=list)
    data_notes: list[str] = Field(default_factory=list)
    unfinished: list[str] = Field(default_factory=list)
    model_calls: int = 0
    cost_usd: float = 0.0
    ms: int = 0
