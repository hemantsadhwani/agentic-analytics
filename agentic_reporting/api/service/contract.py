"""The shapes that cross the edge: what a request may hold, and what an answer and an error look like."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_BODY = 4096          # the same cap the Lambda handlers had


class AskRequest(BaseModel):
    """A question for the public chat. Meaning (length after trimming, control characters,
    known metric) is checked by the chat core, which owns those rules."""
    model_config = ConfigDict(extra="ignore")
    question: str = Field(max_length=MAX_BODY, examples=["What were internet sales in Canada in 2013?"])
    metric: str | None = Field(default=None, max_length=64,
                               description="A governed metric name: the reply to a clarifying question.")


class TurnRequest(BaseModel):
    """One turn in YOUR chat. Who you are comes from the token, never from the body."""
    model_config = ConfigDict(extra="ignore")
    message: str = Field(max_length=MAX_BODY)
    thread: str | None = Field(default=None, max_length=128)


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    skill: str = Field(max_length=128, examples=["monthly-business-review"])


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    decision: str = Field(max_length=16, examples=["approve"])
    note: str = Field(default="", max_length=MAX_BODY)
    edits: dict[str, Any] | None = None


SERIES = r"^[^#\x00-\x1f\x7f]{1,120}$"      # a forecast series id: "total", "Bikes|Northwest"
PERIOD = r"^\d{4}-(0[1-9]|1[0-2])$"
REVIEW_ID = r"^[A-Za-z0-9_-]{1,64}$"


class ReviewOpenRequest(BaseModel):
    """Ask the demand-planning agent to review one forecast series for one month. A series and a
    month, nothing else: the agent reads its own numbers. Who asks comes from the token."""
    model_config = ConfigDict(extra="ignore")
    series_id: str = Field(pattern=SERIES, examples=["total"])
    period: str = Field(pattern=PERIOD, examples=["2013-06"])
    investigation_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.:-]{1,64}$",
                                         description="The investigation that found the miss.")
    again: bool = Field(default=False, description=(
        "Run the review again. False: a review of this month that is running, waiting or "
        "completed is returned as it is. True: only a running one is; the agent is asked for a "
        "new review, which replaces one that still waits for a demand planner."))


class ReviewDecisionRequest(BaseModel):
    """A demand planner's decision on a review that waits for one. The agent checks the
    planner group and that the signer is not the person who asked."""
    model_config = ConfigDict(extra="ignore")
    decision: Literal["approve", "decline"]
    comment: str = Field(default="", max_length=300)


class Answer(BaseModel):
    """The checked answer (documentation of the main fields; the body carries a few more)."""
    model_config = ConfigDict(extra="allow")
    status: str
    question: str
    text: str
    route: str
    sql: str | None = None
    columns: list[str] = []
    rows: list[list[Any]] = []
    rows_truncated: bool = False
    assumptions: list[str] = []
    citations: list[dict[str, str]] = []
    check: dict[str, Any] | None = None
    model: str | None = None
    cost_usd: float = 0.0


class Problem(BaseModel):
    """Every error has this shape."""
    error: str
    message: str | None = None


ERRORS: dict[int | str, dict[str, Any]] = {c: {"model": Problem} for c in (400, 401, 403, 413, 429, 503)}
