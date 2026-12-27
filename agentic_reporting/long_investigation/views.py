"""What the page gets about a long investigation. Shapes only; ``desk`` fills them.

A view is made for one person at one moment. It never says who owns a job or a case: only
whether it is yours.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agentic_reporting.investigate.wire import WireInvestigation

Status = Literal["queued", "running", "waiting", "approved", "rejected", "cancelled", "expired",
                 "stopped", "failed"]


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LongTask(_View):
    """One task so far: what an agent was asked, in which round, and how it went."""
    id: str
    label: str
    ask: str
    round: int
    status: Literal["waiting", "done", "failed", "skipped"]
    note: str = ""


class LongDecision(_View):
    """What a person said. The job does it a moment later."""
    what: Literal["approve", "reject", "cancel", "expired"]
    name: str = ""
    note: str = ""
    at: str


class SimilarCase(_View):
    """A similar past case that was tested first. ``holds``: today's numbers say the same."""
    id: str
    holds: bool


class LongAnswer(_View):
    text: str
    data_as_of: str | None
    similar: list[SimilarCase] = Field(default_factory=list)
    investigation: WireInvestigation


class LongJob(_View):
    """One job. ``answer`` is there while it waits and once it is approved."""
    id: str
    question: str
    understood: list[str] = Field(default_factory=list)
    status: Status
    doing: str = ""                       # choose | test | write | ask, while it runs
    round: int = 0
    # goal | budget | nothing_new | nothing_left | no_parts | no_change | rounds | time
    rounds_ended: str = ""
    why: str = ""                         # why the job ended, when no approval ended it
    asked_at: str
    updated_at: str
    waits_until: str | None = None
    spent_usd: float = 0.0
    budget_usd: float
    model_calls: int = 0
    mine: bool
    can_decide: bool = False              # you may approve it
    decision: LongDecision | None = None
    tasks: list[LongTask] = Field(default_factory=list)
    answer: LongAnswer | None = None


class LongJobs(_View):
    """Your jobs, and the jobs of others that wait for an approver (only for an approver)."""
    jobs: list[LongJob] = Field(default_factory=list)
    to_decide: list[LongJob] = Field(default_factory=list)


class LongRefused(_View):
    """Why no job was started. ``options``: questions to ask instead, or a metric to choose."""
    error: str
    message: str
    options: list[dict[str, str]] = Field(default_factory=list)
    job: str | None = None                # the job of yours that already runs


class PastCase(_View):
    """A past case: where a change sat, never a figure. ``mine``: you may delete it."""
    id: str
    question: str
    metric: str
    filters: list[str]
    periods: list[str]
    direction: str
    place: str                            # "Canada, by country"
    found_at: str
    expires_at: str
    mine: bool


class PastCases(_View):
    cases: list[PastCase] = Field(default_factory=list)
