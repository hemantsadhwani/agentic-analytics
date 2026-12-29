"""What the page gets about the agents and their quality. Shapes only.

``agent_cards`` fills ``AgentCards``, ``quality`` fills ``Quality``. A number that nobody has measured
is None, never 0, so that the page can say "not measured".
"""

from __future__ import annotations

from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from agentic_reporting.core.agent_manifest import AgentManifest
from agentic_reporting.core.feedback_record import Signal

Share = Annotated[float, Field(ge=0, le=1)]
Week = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="The Monday the week starts on.")]


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- GET /api/agents --------------------------------------------------------------------------------

class AgentNumbers(_View):
    """One agent's part of the Operations page: its last 24 hours."""
    runs: int
    errors: int
    p50_seconds: float | None
    cost_usd: float


class AgentCard(_View):
    """One agent: its ``agent.yaml``, the prompts and skills of this release, and how it does today."""
    manifest: AgentManifest
    prompt_hashes: dict[str, str]
    skill_hashes: dict[str, str]
    numbers: AgentNumbers | None


class AgentCards(_View):
    """Every agent of the release that is running. ``calls_without_stamp`` names, in words, the model calls
    whose trace does not say which agent, prompt and release made them."""
    release: str
    agents: list[AgentCard]
    calls_without_stamp: list[str]


# --- GET /api/quality -------------------------------------------------------------------------------

class AgentScore(_View):
    """What the release gate measured for one agent in one release."""
    agent: str
    release: str
    score: Share
    pass_mark: Share
    measured_at: AwareDatetime


class WeekCount(_View):
    """How often one signal was given in one week."""
    week: Week
    signal: Signal
    count: int


class ImprovementNote(_View):
    """One change that the improvement team proposed: what was wrong, the test that failed because of it,
    and the fix. ``pull_request`` is a search that finds its pull request, or None."""
    id: str
    at: AwareDatetime
    agent: str
    found: str
    file: str | None
    failing_test: str | None
    fix: str | None
    pull_request: str | None


class PlantedFaults(_View):
    """The proof of the improvement team: faults put in on purpose, and what became of them."""
    planted: int
    found: int
    fixed: int
    bad_fixes_let_through: int
    ran_at: AwareDatetime


class Quality(_View):
    """The Quality page. ``planted_faults`` is None while the proof has not run. No fault is planted in the
    agents of ``without_planted_fault``, so the proof says nothing about them."""
    scores: list[AgentScore]
    feedback: list[WeekCount]
    notes: list[ImprovementNote]
    planted_faults: PlantedFaults | None
    without_planted_fault: list[str]


# --- POST /api/feedback -----------------------------------------------------------------------------

class FeedbackKept(_View):
    """The id of the feedback record that was written."""
    id: str
