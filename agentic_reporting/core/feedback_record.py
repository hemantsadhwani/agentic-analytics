"""The one feedback record: every signal about an answer, a case or a report has this shape (ADR-0056).

    line = Feedback(...).to_json_line()      # one line of feedback/YYYY-MM-DD.jsonl
    record = from_json_line(line)            # the same record; ValueError for anything unknown

**No free text.** Every field is a code from a list, an id or a time, and none allows a space. So
nothing a visitor typed can be stored here by mistake.

``agent`` is the agent the signal is about, by its folder name. It is None when the signal is about
code, such as the watcher; then there is no prompt and no model either.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

Signal = Literal["approve", "reject", "edit", "dismiss", "thumb_up", "thumb_down", "correction",
                 "check_failed", "repair_used", "refused", "limit_hit", "outcome"]

# What a person says is wrong with a text. ``wrong_fact``: it is untrue, even when each number is right.
EDIT_REASONS = ("wrong_fact", "wrong_emphasis", "wording", "hedging", "too_long", "missing_point")
# What a check can find: in a text, then in the query a model wrote.
CHECKS = ("wrong_number", "wrong_period", "no_source", "cause_word", "too_long", "wrong_format",
          "wrong_query")

# The reasons each signal may give. An empty list: the signal says it all.
REASONS: dict[Signal, tuple[str, ...]] = {
    "approve": (),
    "reject": EDIT_REASONS,
    "edit": EDIT_REASONS,
    "dismiss": ("not_a_real_change",),
    "thumb_up": (),
    "thumb_down": (),
    "correction": (),
    "check_failed": CHECKS,
    "repair_used": CHECKS,
    "refused": ("unsafe_text", "not_allowed", "not_understood", "no_data"),
    "limit_hit": ("calls", "usd", "deadline", "daily_cap"),
    "outcome": ("cause_confirmed", "not_the_cause", "no_action_needed")}
NEEDS_A_REASON = frozenset({"edit", "dismiss", "outcome"})

_NAME = r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$"
Name = Annotated[str, Field(pattern=_NAME, max_length=200)]
Giver = Annotated[str, Field(pattern=r"^(u:[A-Za-z0-9][A-Za-z0-9._@+-]{0,127}|system:[a-z_]{1,32}|visitor)$")]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Subject(_Record):
    """What the signal is about."""
    kind: Literal["case", "report", "answer"]
    id: Name


class Prompt(_Record):
    """The prompt file that was used, and the hash of its text."""
    name: Name
    hash: str = Field(pattern=r"^[0-9a-f]{8,64}$")


class Feedback(_Record):
    """One signal, about one thing, from one giver."""
    id: str = Field(pattern=r"^f-[A-Za-z0-9-]{1,80}$")
    at: AwareDatetime
    signal: Signal
    reason: str | None = None
    subject: Subject
    agent: Name | None = None
    trace_id: Name | None = None
    release: Name
    prompt: Prompt | None = None
    model: Name | None = None
    by: Giver

    @model_validator(mode="after")
    def _reason_is_known(self) -> Feedback:
        if self.reason is None:
            if self.signal in NEEDS_A_REASON:
                raise ValueError(f"the signal {self.signal} needs a reason")
        elif self.reason not in REASONS[self.signal]:
            raise ValueError(f"unknown reason for the signal {self.signal}")
        return self

    def to_json_line(self) -> str:
        """The record as one line of JSON, without the line's end."""
        return self.model_dump_json()


def as_name(model: str | None) -> str | None:
    """A model's shown name in the letters a record takes ("Nova Micro (fine-tuned)" has spaces), or None."""
    name = re.sub(r"[^A-Za-z0-9._:/-]+", "-", model or "").strip("-")
    return name if re.match(_NAME, name) else None


def from_json_line(line: str) -> Feedback:
    """The record in one line of the file; ``ValueError`` when it is not one we know."""
    return Feedback.model_validate_json(line)
