"""What a caller sends to the tower's routes. What they get back is in ``workflows/tower/views.py``
and ``core/quality_views.py``, beside the code that fills it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from agentic_reporting.core.feedback_record import Subject
from agentic_reporting.workflows.tower.records import (
    Decision,
    DraftTitle,
    EditReason,
    Outcome,
    TicketBody,
)

# The months the forecast store can check: the only ones with a forecast made one month ahead.
ReplayMonth = Literal["2013-06", "2013-07", "2013-08", "2013-09"]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReplayRequest(_Request):
    """Replay one past month of the sample data. No month: the first one you did not use today."""
    month: ReplayMonth | None = None


class CaseDecisionRequest(_Request):
    """An approver's decision about the proposed ticket. An edit brings the new words and a reason."""
    decision: Literal["approve", "reject", "edit"]
    reason: EditReason | None = None
    edited_title: DraftTitle | None = None
    edited_body: TicketBody | None = None

    def made_by(self, person: str, at: datetime) -> Decision:
        """The decision as it is kept; ``ValueError`` when its parts do not fit together."""
        return Decision(**self.model_dump(), by=person, at=at)


class OutcomeRequest(_Request):
    """How the ticket ended."""
    outcome: Outcome


class ThumbSubject(Subject):
    """The answer or the case a thumb is about."""
    kind: Literal["case", "answer"]


class ThumbRequest(_Request):
    """A thumb up or down on one answer or case. No free text."""
    signal: Literal["thumb_up", "thumb_down"]
    subject: ThumbSubject
