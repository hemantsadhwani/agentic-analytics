"""What the page gets about cases. Shapes only; the two desks fill them.

A whole case is sent as the ``Case`` record itself, so it has no view here. ``workflows/tower/desk.py``
fills the first half of this file, ``agents/action/desk.py`` the second.
"""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from agentic_reporting.workflows.tower.records import (
    Case,
    CaseId,
    ClosedAs,
    ProposedAction,
    ReplayRun,
    RuleResult,
    Step,
)
from agentic_reporting.workflows.tower.sighting import CaseKind, Month

RowState = Literal["waiting", "running", "done", "failed"]


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- filled by the tower's desk ---------------------------------------------------------------------

class ReplayStarted(_View):
    """The replay run that began, and the past month it replays."""
    run_id: ReplayRun
    month: Month


class Summary(_View):
    """The tiles of the control room, counted over the cases the caller may see."""
    open_cases: int
    approvals_waiting: int = Field(description="Cases that wait for a decision. A kept yes is not one.")
    agents_at_work: int
    cost_today_usd: float


class CaseSummary(_View):
    """One line in a list of cases."""
    id: CaseId
    kind: CaseKind
    title: str
    series: str
    month: Month
    status: Step
    closed_as: ClosedAs | None
    yes_kept: bool = Field(description="A person said yes, and no ticket is open yet.")
    replay_run: ReplayRun | Literal[""]
    opened_at: AwareDatetime
    closes_at: AwareDatetime


class CaseList(_View):
    """The cases the caller may see, newest first."""
    cases: list[CaseSummary]


class BoardRow(_View):
    """One step of a case, or one specialist inside a step, as it is now."""
    step: Step
    specialist: str = Field(default="", description="Empty for the step itself.")
    label: str
    state: RowState
    started_at: AwareDatetime | None = None
    seconds: float | None = None
    found: str = Field(default="", description="One plain line, once it is done or failed.")


class Board(_View):
    """The live board of one case, in the order the work is done. A step the case skips has no row."""
    case_id: CaseId
    status: Step
    cost_usd: float
    rows: list[BoardRow]


# --- filled by the action desk ----------------------------------------------------------------------

class WaitingAction(_View):
    """One proposed ticket that waits for a person. ``yes_kept``: it was approved, but its ticket could not
    be opened, so the same yes must be sent once more."""
    case_id: CaseId
    title: str
    action: ProposedAction
    rules: list[RuleResult]
    replay: bool
    yes_kept: bool
    opened_at: AwareDatetime
    closes_at: AwareDatetime
    you_may_decide: bool


class Approvals(_View):
    """Every proposed ticket the caller may see that waits, the oldest first."""
    actions: list[WaitingAction]


class AuditRow(_View):
    """One decision: when, who, what about, and why. ``who`` is a first name, never an id."""
    at: AwareDatetime
    who: str
    decision: Literal["approve", "reject", "edit", "dismiss", "outcome"]
    reason: str = Field(default="", description="The reason code, or the outcome of a ticket.")
    about: Literal["case", "report"]
    id: str
    title: str


class Audit(_View):
    """Every decision the caller may see, newest first."""
    rows: list[AuditRow]


def summary_of(case: Case) -> CaseSummary:
    """The line of ``case`` in a list."""
    return CaseSummary(yes_kept=case.yes_kept, **case.model_dump(include=set(CaseSummary.model_fields)))


def waiting_action(case: Case, you_may_decide: bool) -> WaitingAction:
    """``case``, which has a proposed ticket, as the Approvals page lists it."""
    return WaitingAction(case_id=case.id, title=case.title, action=case.action, rules=case.rules,
                         replay=case.replay, yes_kept=case.yes_kept, opened_at=case.opened_at,
                         closes_at=case.closes_at, you_may_decide=you_may_decide)
